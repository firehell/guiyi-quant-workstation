"""Three local forward accounts. No broker or outbound order adapter."""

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
from guiyi_quant.htdy_paper import CAPITAL, PRODUCTS, frequencies, product, require
from guiyi_quant.htdy_paper.journal import canonical
from guiyi_quant.htdy_paper.local import LocalPaper, _restore, _wire
from guiyi_quant.htdy_paper.session import Account

BASE = runtime_directory() / "htdy-forward"
ROOT = BASE / "accounts"
GROUPS = ("A", "B", "B_SECTOR")
LIMIT_CONTRACTS = {"PK2703", "UR2703"}
VERIFIED_LIMITS = ("LIMIT_DIRECT", "LIMIT_MATCH")
MINUTE = timedelta(minutes=1)
PROFILE = dict(
    version="htdy_prefix32_live_minimum_v1",
    capital=str(CAPITAL),
    slip=1,
    frequencies={g: frequencies(g) for g in GROUPS},
    auto_order=False,
    mode="LOCAL_PAPER_FORWARD",
    fee_policy="rqdata_observed_simulation_fee_v1",
)


def utc():
    return datetime.now(UTC)


def stamp(t):
    return t.astimezone(UTC).isoformat(timespec="microseconds")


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


def safe_file(p):
    st = p.lstat()
    require(
        p.is_file()
        and p.resolve() == p
        and st.st_nlink == 1
        and st.st_uid == os.getuid()
        and not st.st_mode & 0o077,
        "UNSAFE_FORWARD_FILE",
    )
    return p


def identity(root):
    data = json.loads(safe_file(root / "profile.json").read_bytes())
    require(
        data["policy"] == PROFILE and re.fullmatch("[0-9a-f]{32}", data["id"]),
        "FORWARD_PROFILE_MISMATCH",
    )
    return data


def check_run_binding(profile, revision, pins):
    """A different runtime requires explicit activation and source/target pins."""
    activated = profile["revision"]
    require(
        re.fullmatch("[0-9a-f]{40}", activated or "")
        and re.fullmatch("[0-9a-f]{40}", revision)
        and (
            (not pins and activated == revision)
            or tuple(pins) == (profile["id"], activated, revision)
        ),
        "FORWARD_REVISION_MISMATCH",
    )


def books(root, profile):
    start = datetime.fromisoformat(profile["activated"])
    return {
        g: LocalPaper(
            root / (g + ".sqlite"), Account(g, start, D(1), 1), strict_existing=True
        )
        for g in GROUPS
    }


def setup(target, revision=None):
    require(
        target.parent.resolve() == target.parent and not os.path.lexists(target),
        "FORWARD_ALREADY_EXISTS",
    )
    root = Path(mkdtemp(dir=target.parent, prefix=".forward-"))
    private(root)
    for name in ("profile.json", "signals.sqlite", *(g + ".sqlite" for g in GROUPS)):
        require(not os.path.lexists(root / name), "FORWARD_ALREADY_EXISTS")
    profile = dict(
        policy=PROFILE, id=uuid4().hex, activated=stamp(utc()), revision=revision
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
        db.execute("INSERT INTO metadata VALUES (?)", (canonical(profile),))
    require(not os.path.lexists(target), "FORWARD_ALREADY_EXISTS")
    os.rename(root, target)
    return profile


def open_db(root, profile, *, readonly=False):
    path = safe_file(root / "signals.sqlite")
    db = sqlite3.connect(
        path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True, timeout=5
    )
    db.execute("PRAGMA trusted_schema=OFF")
    require(
        db.execute("SELECT profile FROM metadata").fetchall()
        == [(canonical(profile),)],
        "FORWARD_IDENTITY_CONFLICT",
    )
    db.row_factory = sqlite3.Row
    return db


def summary(state, entries):
    fills = [
        e["effect"]
        for _, e in entries
        if e["operation"] == "execute" and e["effect"] is not None
    ]
    daily = [
        e["effect"]
        for _, e in entries
        if e["operation"] == "mark" and e["effect"]["settlement"]
    ]
    peak = CAPITAL
    dd = D(0)
    for item in daily:
        value = D(item["equity"][1])
        peak = max(peak, value)
        dd = max(dd, (peak - value) / peak)
    return dict(
        last_command_at=stamp(state.last_event) if state.last_event else None,
        daily_drawdown=str(dd),
        daily_equity={x["day"][1]: x["equity"][1] for x in daily},
        fees=str(sum((D(x["fee"][1]) for x in fills), D(0))),
        rejected=sum(
            e["operation"] == "plan" and e["effect"][1]["role"] == "REJECT"
            for _, e in entries
        ),
        no_fill=sum(
            e["operation"] == "execute" and e["effect"] is None for _, e in entries
        ),
        net_at_last_mark=str(state.equity - CAPITAL),
        equity=str(state.equity),
        available=str(state.available),
        margin=str(state.margin),
        frozen=str(state.frozen),
        positions={x.contract: x.signed for x in state.positions},
        pending=len(state.pending),
        deferred=len(state.deferred),
        ledger_entries=len(entries),
        fills=len(fills),
        closed=sum(f["effect"] != "open" for f in fills),
        settled=str(state.settled_day) if state.settled_day else None,
    )


def recent_value(db, state):
    """Read-only mark based on the latest recorded physical prices. Never a settlement."""
    if not state.positions or not state.open_day:
        return None
    value, margin, dates = state.balance, D(0), {}
    for lot in state.positions:
        p = product(lot.contract)
        row = db.execute(
            "SELECT endpoint,price FROM bars WHERE day=? AND symbol=? AND period='1m' ORDER BY endpoint DESC LIMIT 1",
            (str(state.open_day), p),
        ).fetchone()
        if not row:
            return None
        price = D(row["price"])
        require(price.is_finite() and price > 0, "FORWARD_MARK_INVALID")
        value += (price - lot.basis) * lot.signed * lot.multiplier
        margin += price * abs(lot.signed) * lot.multiplier * lot.rate
        dates[lot.contract] = row["endpoint"]
    return dict(
        endpoints=dates, equity=str(value), margin=str(margin), net=str(value - CAPITAL)
    )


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


def report(root):
    from scripts.research import htdy_forward_terms as provider

    profile = identity(root)
    with closing(open_db(root, profile, readonly=True)) as db:
        result = {}
        for g, b in books(root, profile).items():
            state, entries = b.audit()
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
        row = db.execute("SELECT * FROM days ORDER BY day DESC LIMIT 1").fetchone()
        streak = 0
        for q in db.execute(
            "SELECT qualified,day,scope FROM days WHERE settled=1 ORDER BY day DESC"
        ):
            if not q["qualified"]:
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
            policy=PROFILE,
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


def candidate(ends, now):
    return next((x for x in ends if x - MINUTE > now), None)


class Forward:
    def __init__(self, root, feed, provider, clock=utc, *, revision=None):
        self.root, self.feed, self.provider, self.clock = root, feed, provider, clock
        self.profile = identity(root)
        self.revision = revision or self.profile["revision"]
        self.start = datetime.fromisoformat(self.profile["activated"])
        self.books = books(root, self.profile)
        self.db = open_db(root, self.profile)
        self.states = {}
        self.commands = {}
        for g, b in self.books.items():
            state, events = b.audit()
            self.states[g] = state
            self.commands[g] = {k: v["effect"] for k, v in events}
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

    def enter(self, day, mapping, clocks, now):
        require(
            set(mapping) == set(clocks) == set(PRODUCTS)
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
            for p in PRODUCTS
            for f in {frequencies(g)[p] for g in GROUPS}
        }
        require(all(self.expected.values()), "FORWARD_SIGNAL_SCHEDULE_UNPROVEN")
        for state in self.states.values():
            for lot in (*state.positions, *state.deferred):
                require(
                    mapping[product(lot.contract)] == lot.contract,
                    "PAPER_OLD_CONTRACT_NEEDS_EXIT",
                )
            require(
                all(x.terms.day == day for x in state.pending), "FORWARD_STALE_ORDER"
            )

        self.since = datetime.fromisoformat(row["after_stamp"])

    def terms(self, p, now):
        spec = self.provider.load_terms(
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
                self.root.parent / "terms", self.day, self.mapping, now
            )
            self.latest.pop("provider", None)
        except Exception as exc:
            self.latest["provider"] = code(exc)
        for p in PRODUCTS:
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
            self.latest["fee_checks"] = {
                p: self.provider.fee_check(
                    self.root.parent / "terms", self.day, c, self.clock()
                )
                for p, c in self.mapping.items()
            }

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
            spec = self.terms(p, now)
            if settlement:
                price = self.provider.load_settlement(
                    self.root.parent / "terms", self.day, lot.contract, now
                )
                rate = self.provider.load_settlement_margin(
                    self.root.parent / "terms", self.day, lot.contract, now, lot.signed
                )
                sources.append([lot.contract, str(price), str(rate), spec.source_id])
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
                at=now,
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
        end = candidate(self.clocks[p], now)
        try:
            spec = self.terms(p, now)
        except ValueError as exc:
            if stage != "signal" or any(
                lot.contract == obs.contract for lot in state.positions
            ):
                raise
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
        self.mark(g, now, "mark/" + key)
        role = self.commit(
            g, key, "plan", signal=obs, terms=spec, now=now, expected_end=end
        )[1]["role"]
        return role

    def execute(self, event, p, end):
        for g, state in self.states.items():
            pending = next(
                (x for x in state.pending if x.terms.contract == self.mapping[p]), None
            )
            if not pending:
                continue
            require(end <= pending.expected_end, "FORWARD_EXECUTION_MINUTE_MISSING")
            if end != pending.expected_end:
                continue
            bar = self.feed.minute(event, pending.terms, 1)
            now = self.clock()
            retry = candidate(self.clocks[p], now)
            self.commit(
                g,
                "execute/" + event.observation_id,
                "execute",
                bar=bar,
                retry_end=retry,
                now=now,
            )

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
            return
        groups = [g for g in GROUPS if frequencies(g)[p] == f]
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

    def decisions(self):
        for g, state in self.states.items():
            for obs in state.reverse:
                self.plan(g, obs, self.clock(), "reverse")
            for obs in self.states[g].deferred:
                if obs.day < self.day:
                    p = product(obs.contract)
                    at = self.clock()
                    intent = self.clocks[p][0]
                    require(at <= intent + FORWARD_MAX_DELAY, "FORWARD_DEFERRED_MISSED")
                    if self.intent_received(p, intent, at):
                        self.plan(g, obs, at, "next")
        rows = self.db.execute(
            "SELECT book,source,signal FROM observations WHERE status='WAIT' ORDER BY rowid"
        ).fetchall()
        for g, source, payload in rows:
            obs = _restore(json.loads(payload))
            now = self.clock()
            require(obs.day == self.day, "FORWARD_CARRIED_WAIT")
            p = product(obs.contract)
            # The native strategy first reacts at the next completed minute.
            intent = next((t for t in self.clocks[p] if t > obs.seen), None)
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
        if "LIMIT_PENDING" in checks.values() and now < datetime.combine(
            self.day, time(18, 35), ZoneInfo("Asia/Shanghai")
        ):
            return
        for p in PRODUCTS:
            if self.ready.get(p) != "READY":
                self.fail(p + ":TERMS_INCOMPLETE")
            for f in {"1m", "60m"} | ({"5m"} if p == "zn" else set()):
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
        for g in GROUPS:
            key = "settle/" + str(self.day)
            if key not in self.commands[g]:
                self.mark(g, now, key, True)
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
        batch = self.feed.poll(day, self.since, self.clock())
        with self.db:
            for event in batch:
                self.receive(event)
            if batch:
                self.db.execute(
                    "UPDATE days SET after_stamp=? WHERE day=?",
                    (stamp(batch[-1].confirmed_at), str(day)),
                )
        if batch:
            self.since = batch[-1].confirmed_at
        with self.db:
            self.decisions()
            self.settle(self.clock())
        self.latest["received"] = len(batch)

    def status(self):
        if self.settled:
            return "SETTLED"
        if all(value == "READY" for value in self.ready.values()):
            return "RUNNING"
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
                at=stamp(utc()),
                latest=last[0] if last else None,
                terms=self.ready,
                day=str(getattr(self, "day", "")),
                issues=sorted(getattr(self, "issues", set())),
                **self.latest,
            ),
        )


def run(root, revision):
    from htdy_forward_feed import Feed
    from scripts.research import htdy_forward_terms as provider

    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    feed = Feed()
    host = Forward(root, feed, provider, revision=revision)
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
    require(not pins or cmd == "run", "FORWARD_COMMAND_INVALID")
    if cmd == "status":
        print(json.dumps(report(ROOT), ensure_ascii=False))
        return
    private(BASE)
    fd = os.open(BASE / "owner.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+"):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        repo = Path(__file__).resolve().parents[2]
        revision = subprocess.check_output(
            ["/usr/bin/git", "-C", str(repo), "rev-parse", "HEAD"], text=True
        ).strip()
        require(re.fullmatch("[0-9a-f]{40}", revision), "FORWARD_REVISION_INVALID")
        if cmd == "init":
            print(json.dumps(setup(ROOT, revision)))
        elif cmd == "run":
            check_run_binding(identity(ROOT), revision, pins)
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
            run(ROOT, revision)
        else:
            raise ValueError("FORWARD_COMMAND_INVALID")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as exc:
        raise SystemExit(code(exc)) from None

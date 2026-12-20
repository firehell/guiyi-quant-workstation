"""Durable local Paper commands with restart verification and no broker I/O."""
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
import fcntl
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from guiyi_quant.paper import FeeSchedule
from . import VERSION, FOUR, SHARED_LIMITS, JMObservation, Observation, ExecutionMinute, require
from .journal import canonical, fingerprint, inspect, journal, private_parent
from .session import Account, FourAccount, Terms
from .execution import INDEPENDENT, LEGACY

_FACTS = {cls.__name__: cls for cls in (FeeSchedule, Observation, JMObservation, ExecutionMinute, Terms)}


def _wire(value):
    if is_dataclass(value):
        # Preserve existing historical drill identities and state frames exactly.
        values = {f.name: _wire(getattr(value, f.name)) for f in fields(value)}
        if isinstance(value, Observation) and value.reference_price is None:
            values.pop("reference_price")
        if isinstance(value, Account) and not value.deferred:
            values.pop("deferred")
        if isinstance(value, Account) and value.execution_policy == LEGACY:
            values.pop("execution_policy")
        return [type(value).__name__, values]
    if type(value) in (date, datetime, Decimal):
        return [type(value).__name__, str(value)]
    if isinstance(value, tuple):
        return ["tuple", [_wire(v) for v in value]]
    if isinstance(value, dict):
        return {k: _wire(v) for k, v in value.items()}
    return value


def _restore(value):
    if isinstance(value, list):
        name, raw = value
        if name == "tuple":
            return tuple(_restore(x) for x in raw)
        if name in ("date", "datetime", "Decimal"):
            return {"date": date.fromisoformat, "datetime": datetime.fromisoformat, "Decimal": Decimal}[name](raw)
        return _FACTS[name](**_restore(raw))
    if isinstance(value, dict):
        return {k: _restore(v) for k, v in value.items()}
    return value


def _reduce(state, operation, facts):
    require(operation in ("plan", "execute", "mark", "defer", "roll_close", "expire", "switch_execution"),
            "PAPER_OPERATION_UNKNOWN")
    with localcontext() as ctx:
        ctx.prec = 38
        updated, effect = getattr(state, operation)(**facts)
    return updated, dict(operation=operation, facts=_wire(facts), effect=_wire(effect), state=_wire(updated))


class LocalPaper:
    """One account per private journal. Replay exact commands before any further append."""

    def __init__(self, path: Path, initial: Account, *, strict_existing: bool = False):
        require(type(strict_existing) is bool, "PAPER_PROFILE_INVALID")
        model = FourAccount if initial.group == FOUR else Account
        execution = INDEPENDENT if initial.group in (*SHARED_LIMITS, FOUR) else LEGACY
        require(initial == model(initial.group, initial.activated, initial.margin_limit, initial.slippage,
                                   execution_policy=execution),
                "PAPER_INITIAL_STATE_NOT_EMPTY")
        self.path = path
        self.initial = initial
        self.strict_existing = strict_existing
        self.identity = {"profile": _wire(initial), "mode": "LOCAL_PAPER"}

    def _create(self):
        # Publish only a complete, bound journal. A racing initializer may
        # open the winner but cannot replace it or adopt an anonymous file.
        private_parent(self.path, create=True)
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if self.path.exists():
                return
            with TemporaryDirectory(dir=self.path.parent) as staging:
                tmp = Path(staging) / "ledger.db"
                with journal(tmp) as db, db:
                    db.execute("CREATE TABLE paper_binding (profile TEXT NOT NULL, "
                               "event_count INTEGER NOT NULL, tip TEXT NOT NULL)")
                    db.execute("INSERT INTO paper_binding VALUES(?, 0, ?)",
                               (canonical(self.identity), fingerprint(VERSION, "identity", self.identity)))
                os.link(tmp, self.path)
                tmp.unlink()
                os.fsync(fd)
        finally:
            os.close(fd)

    def initialize(self) -> Account:
        """Atomically create a new bound account or verify the entire existing log."""
        self._create()
        return self.read()

    def _recover(self, db):
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        require("events" in tables, "PAPER_IDENTITY_MISSING")
        entries, tip = inspect(db, self.identity)
        bound = "paper_binding" in tables
        if bound:
            require(db.execute("SELECT profile,event_count,tip FROM paper_binding").fetchall()
                    == [(canonical(self.identity), len(entries), tip)], "PAPER_CHAIN_DIVERGED")
        else:
            # Old non-empty drills already bind identity through their first hash.
            require(entries and not self.strict_existing, "PAPER_IDENTITY_MISSING")
        state = self.initial
        for _, data in entries:
            state, replay = _reduce(state, data["operation"], _restore(data["facts"]))
            require(canonical(replay) == canonical(data), "PAPER_REPLAY_MISMATCH")
        return state, entries, tip, bound

    def audit(self) -> tuple[Account, list[tuple[str, dict]]]:
        with journal(self.path, readonly=True) as db:
            state, entries, _, _ = self._recover(db)
            return state, entries

    def read(self):
        return self.audit()[0]

    def commit(self, command_id: str, operation: str, **facts):
        """Commit before returning. Duplicate delivery produces no second effect."""
        require(type(command_id) is str and command_id.strip(), "PAPER_COMMAND_ID")
        if not self.path.exists():
            require(not self.strict_existing, "PAPER_LEDGER_MISSING")
            self._create()
        with journal(self.path, create=False) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state, entries, tip, bound = self._recover(db)
            for key, data in entries:
                if key == command_id:
                    require(operation == data["operation"] and canonical(_wire(facts)) == canonical(data["facts"]),
                            "PAPER_EVENT_CONFLICT")
                    return state, None
            updated, event = _reduce(state, operation, facts)
            body = canonical(event)
            tip = fingerprint(tip, command_id, body)
            count = len(entries) + 1
            db.execute("INSERT INTO events VALUES(?,?,?,?)", (count, command_id, body, tip))
            if bound:
                db.execute("UPDATE paper_binding SET event_count=?, tip=?", (count, tip))
            return updated, event["effect"]

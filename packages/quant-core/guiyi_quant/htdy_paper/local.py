"""Durable operator-driven local Paper commands, deliberately no active host."""
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path

from guiyi_quant.paper import FeeSchedule
from . import Observation, ExecutionMinute, require
from .journal import append, canonical, inspect, journal
from .session import Account, Terms

_FACTS = {cls.__name__: cls for cls in (FeeSchedule, Observation, ExecutionMinute, Terms)}


def _wire(value):
    if is_dataclass(value):
        return [type(value).__name__, {f.name: _wire(getattr(value, f.name)) for f in fields(value)}]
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
    require(operation in ("plan", "execute", "mark"), "PAPER_OPERATION_UNKNOWN")
    with localcontext() as ctx:
        ctx.prec = 38
        updated, effect = {"plan": state.plan, "execute": state.execute, "mark": state.mark}[operation](**facts)
    return updated, dict(operation=operation, facts=_wire(facts), effect=_wire(effect), state=_wire(updated))


class LocalPaper:
    """One account per private journal. Replay exact commands before any further append."""

    def __init__(self, path: Path, initial: Account):
        require(initial == Account(initial.group, initial.activated, initial.margin_limit, initial.slippage),
                "PAPER_INITIAL_STATE_NOT_EMPTY")
        self.path = path
        self.initial = initial
        self.identity = {"profile": _wire(initial), "mode": "LOCAL_PAPER"}

    def _recover(self, db):
        entries, _ = inspect(db, self.identity)
        state = self.initial
        for _, data in entries:
            state, replay = _reduce(state, data["operation"], _restore(data["facts"]))
            require(canonical(replay) == canonical(data), "PAPER_REPLAY_MISMATCH")
        return state, entries

    def read(self):
        with journal(self.path) as db:
            return self._recover(db)[0]

    def commit(self, command_id: str, operation: str, **facts):
        """Commit before returning. Duplicate delivery produces no second effect."""
        require(type(command_id) is str and command_id.strip(), "PAPER_COMMAND_ID")
        with journal(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            state, entries = self._recover(db)
            for key, data in entries:
                if key == command_id:
                    require(operation == data["operation"] and canonical(_wire(facts)) == canonical(data["facts"]),
                            "PAPER_EVENT_CONFLICT")
                    return state, None
            updated, event = _reduce(state, operation, facts)
            # append checks the prefix again while still holding the account lock.
            append(db, self.identity, entries + [(command_id, event)])
            return updated, event["effect"]

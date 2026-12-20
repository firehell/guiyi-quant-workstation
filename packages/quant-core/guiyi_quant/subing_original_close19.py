"""Isolated audit of three distinct day-close statements. No strategy entry point."""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from .subing_original.account import OriginalAccount
from .subing_original.exits import ExitObligation

LOCAL = timezone(timedelta(hours=8))
CLOCKS = ("14:50", "14:55", "14:58")
CONTRACT = "JM2605"


def assess(account: OriginalAccount, *, end: datetime, day_close: datetime, unresolved: bool,
           given_short: bool):
    """Price only the remaining lots. Exit fees and later minute prices are unknown."""
    if (end.utcoffset() is None or day_close.utcoffset() is None
            or type(unresolved) is not bool or type(given_short) is not bool):
        raise ValueError("CLOSE19_CONTEXT")
    local = end.astimezone(LOCAL)
    clock = local.strftime("%H:%M")
    if (clock not in CLOCKS or local.second or local.microsecond
            or day_close != datetime.combine(local.date(), time(15), LOCAL)):
        raise ValueError("CLOSE19_CLOCK")
    minute = account.marks.get(CONTRACT)
    if minute is None or set(account.positions) - {CONTRACT}:
        raise ValueError("CLOSE19_SCOPE")
    bar = minute.execution.bar
    if (bar.bar_end != end or bar.physical_contract != CONTRACT or bar.product != "jm"
            or bar.frequency != "1m" or bar.trading_day != local.date() or bar.session_close_at != day_close
            or not bar.observation_eligible or bar.confirmed_at is None or bar.confirmed_at > end
            or minute.received_at != end or account.last_received_at != end or minute.facts_known_at > end
            or account.last_command_at is None or account.last_command_at > end or not minute.active_rank1
            or account.rank1.get("jm") != CONTRACT or account.unproven_marks):
        raise ValueError("CLOSE19_MARK")
    position = account.positions.get(CONTRACT)
    known = end + timedelta(microseconds=1)
    record = dict(day=bar.trading_day, clock=clock, mark=bar.close, source=bar.source_identity,
                  known_at=known, position_id=None, quantity=0, gross=None, after_open_fee=None,
                  status="FLAT", unresolved=unresolved, pending=CONTRACT in account.pending_exits)
    if not position:
        if unresolved or record["pending"]:
            raise ValueError("CLOSE19_ORPHAN")
        return record, None
    if position.side != ("SHORT" if given_short else "LONG") or position.contract != CONTRACT:
        raise ValueError("CLOSE19_SIDE")
    fills = [f for f in account.fills if f.decision_id == position.position_id and f.action == "OPEN"]
    if (len(fills) != 1 or fills[0].side != position.side or fills[0].contract != CONTRACT
            or fills[0].fill_at > end or not 0 < position.quantity <= fills[0].quantity
            or any(lot.price != fills[0].price or lot.quantity <= 0 for lot in position.lots)):
        raise ValueError("CLOSE19_OPENING")
    entry = fills[0]
    sign = -1 if given_short else 1
    gross = sum(((bar.close - lot.price) * sign * lot.quantity * minute.execution.facts.multiplier
                 for lot in position.lots), Decimal(0))
    if account.equity() - account.cash != gross:
        raise ValueError("CLOSE19_ACCOUNT_PARITY")
    fee = entry.fee if entry.quantity == position.quantity else None
    record.update(position_id=position.position_id, quantity=position.quantity,
                  entry=entry.price, opening_fill=entry.fill_id, gross=gross,
                  opening_fee=fee, fee_status="UNALLOCATED_AFTER_REDUCTION" if fee is None else "KNOWN",
                  after_open_fee=gross - fee if fee is not None else None,
                  status=("UNRESOLVED" if unresolved else "PENDING" if record["pending"] else
                          "LOSS" if gross < 0 else "EVEN" if gross == 0 else "GAIN"))
    if not given_short or clock == CLOCKS[0] or record["status"] != "LOSS":
        return record, None
    identity = f"close19:given:{position.position_id}:{end.isoformat()}"
    return record, ExitObligation(identity, position.position_id, CONTRACT, "CLEAR", position.quantity,
                                  position.quantity, known, ("TEACHING_GROSS_LOSS_ONLY",), (bar.source_identity,))

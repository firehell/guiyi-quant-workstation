"""Headless, read-only SimNow account observer using the pinned VeighNa runtime."""

import argparse
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, date, datetime
import fcntl
from importlib.metadata import version
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import signal
import stat
import sys
from threading import Event as Flag, RLock
from time import monotonic

import psycopg

from app.simulation_center.config import ObserverConfig, read_config
from app.simulation_center.readback import Readback, ReadbackError, SECTIONS
from app.private_settings import read_private_settings_content
from app.simulation_center.store import Writer, preflight_writer
from guiyi_quant.simnow_execution.supervisor import global_account_lock
from simnow_statement import StatementReader

EVENT = "eGuiyiSimulationObserver"
QUERY_METHODS = {
    "account": "reqQryTradingAccount", "positions": "reqQryInvestorPosition",
    "orders": "reqQryOrder", "fills": "reqQryTrade",
}
QUERY_INTERVAL = 1.1
QUERY_TIMEOUT = 8
SAMPLE_INTERVAL = 30
VERIFY_TIMEOUT = 45
VERIFY_INTERVAL = 2.2
AUTH_NOT_INITED = 7
AUTH_RETRY_DELAYS = (60, 300, 900)


class _ConnectionRejected(ReadbackError):
    def __init__(self, stage: str, code: int):
        self.stage = stage
        self.code = code if type(code) is int else 0
        super().__init__(f"{stage} code={self.code}")

    @property
    def not_ready(self) -> bool:
        return self.stage == "NATIVE_AUTH_REJECTED" and self.code == AUTH_NOT_INITED


class PilotUnsent(ReadbackError):
    """The guarded native submit did not reach reqOrderInsert."""


def _query_diagnostic(event, **fields):
    print("SIMNOW_QUERY " + json.dumps({"event": event, **fields}, separators=(",", ":")), file=sys.stderr, flush=True)


def build_gateway(messages: Queue, overflow: Flag, *, single_connection: bool = False, query_diagnostics: bool = False,
                  subing_contract: str | None = None):
    from vnpy.event import Event, EventEngine
    from vnpy.trader.engine import MainEngine
    from vnpy.trader.setting import SETTINGS
    from vnpy_ctp.gateway.ctp_gateway import CtpGateway, CtpTdApi

    class ObservationTd(CtpTdApi):
        front_seen = False
        front_open = False
        auth_resolved = False
        login_resolved = False

        def onFrontConnected(self):
            if single_connection and self.front_seen:
                return
            self.front_seen = True
            self.front_open = True
            self.auth_resolved = False
            self.login_resolved = False
            self.gateway.emit("front_connected")
            super().onFrontConnected()

        def onFrontDisconnected(self, reason):
            self.front_open = False
            self.login_status = False
            self.gateway.emit("disconnected", reason if type(reason) is int else None)

        def onRspAuthenticate(self, data, error, reqid, last):
            if not self.front_open or self.auth_resolved or not last or reqid != self.reqid:
                return
            self.auth_resolved = True
            if (error.get("ErrorID") or data.get("BrokerID") != self.brokerid
                    or data.get("UserID") != self.userid or data.get("AppID") not in (None, self.appid)):
                self.auth_failed = True
                self.gateway.emit("login_failed", "NATIVE_AUTH_REJECTED", error.get("ErrorID", 0))
            else:
                self.auth_status = True
                self.login()

        def onRspUserLogin(self, data, error, reqid, last):
            if not self.front_open or self.login_resolved or not last or reqid != self.reqid:
                return
            self.login_resolved = True
            if (error.get("ErrorID") or data.get("BrokerID") != self.brokerid
                    or data.get("UserID") != self.userid or not data.get("TradingDay")):
                self.login_failed = True
                self.gateway.emit("login_failed", "NATIVE_LOGIN_REJECTED", error.get("ErrorID", 0))
                return
            if subing_contract:
                try:
                    front, session = data["FrontID"], data["SessionID"]
                    reference = int(data["MaxOrderRef"].strip() or "0")
                    datetime.strptime(data["TradingDay"], "%Y%m%d")
                    if len(data["TradingDay"]) != 8 or type(front) is not int or front <= 0 or type(session) is not int or session == 0 or not 0 <= reference < 10**12:
                        raise ValueError
                except (AttributeError, KeyError, TypeError, ValueError):
                    self.gateway.emit("login_failed", "NATIVE_ORDER_SESSION_UNPROVEN", 0)
                    return
                self.frontid, self.sessionid, self.order_ref = front, session, reference
            self.login_status = True
            self.gateway.emit("login", data["TradingDay"])
            # The stock login callback would send reqSettlementInfoConfirm here.

        def onRspQryInstrument(self, data, error, reqid, last):
            if subing_contract:
                self.gateway.emit("instrument", reqid, data, error.get("ErrorID", 0), last)

        def onRspQrySettlementInfo(self, data, error, reqid, last):
            self.gateway.statements.reply(data, error, reqid, last)

        def onRspQrySettlementInfoConfirm(self, data, error, reqid, last):
            if subing_contract:
                self.gateway.emit("settlement", reqid, data, error.get("ErrorID", 0), last)

        def onRspSettlementInfoConfirm(self, data, error, reqid, last):
            if subing_contract:
                self.gateway.emit("settlement", reqid, data, error.get("ErrorID", 0), last)

        def onRspOrderInsert(self, data, error, reqid, last):
            if subing_contract and last:
                self.gateway.pilot_rejection(data, error, reqid)

        def onErrRtnOrderInsert(self, data, error):
            if subing_contract:
                self.gateway.pilot_rejection(data, error, None)

        def onRtnOrder(self, data):
            self.gateway.emit("changed")

        def onRtnTrade(self, data):
            self.gateway.emit("changed")

        def onRspQryTradingAccount(self, data, error, reqid, last):
            self.gateway.emit("reply", "account", reqid, data, error.get("ErrorID", 0), last)

        def onRspQryInvestorPosition(self, data, error, reqid, last):
            self.gateway.emit("reply", "positions", reqid, data, error.get("ErrorID", 0), last)

        def onRspQryOrder(self, data, error, reqid, last):
            self.gateway.emit("reply", "orders", reqid, data, error.get("ErrorID", 0), last)

        def onRspQryTrade(self, data, error, reqid, last):
            self.gateway.emit("reply", "fills", reqid, data, error.get("ErrorID", 0), last)

        def onRspError(self, error, reqid, last):
            if self.gateway.statements.reply(None, error, reqid, last):
                return
            code = error.get("ErrorID")
            if type(code) is int and code != 0:
                self.gateway.emit("response_error", reqid, code, last)

        def send_order(self, req):
            raise ReadbackError("OBSERVER_READ_ONLY")

        def cancel_order(self, req):
            raise ReadbackError("OBSERVER_READ_ONLY")

    class ObservationGateway(CtpGateway):
        def __init__(self, event_engine, gateway_name):
            super().__init__(event_engine, gateway_name)
            self.td_api = ObservationTd(self)
            self.fence = 0
            self.fence_lock = RLock()
            self.statements = StatementReader()
            self.settled = False
            self.pilot_request = None
            self.pilot_volume = None

        def emit(self, *message):
            with self.fence_lock:
                if message[0] in {"login", "disconnected", "login_failed", "changed", "order_rejected"}:
                    self.fence += 1
                if message[0] in {"login", "disconnected", "login_failed"}:
                    self.settled = False
                    self.pilot_volume = None
                if message[0] == "login":
                    self.pilot_day = datetime.strptime(message[1], "%Y%m%d").date().isoformat() if subing_contract else None
                if message[0] == "reply":
                    message = (*message, self.fence, datetime.now(UTC))
                self.event_engine.put(Event(EVENT, message))

        def check_fence(self, fence):
            with self.fence_lock:
                if self.fence != fence:
                    raise ReadbackError("NATIVE_FENCE_CHANGED")

        def publish(self, writer, snapshots, fence):
            self.check_fence(fence)
            writer.publish(*snapshots)
            with self.fence_lock:
                return self.fence == fence

        def connect(self, config: ObserverConfig):
            self.td_api.connect(config.front, config.user, config.password,
                                "9999", config.auth_code, config.app_id)

        def query(self, section, collect):
            self.query_code = None
            if not self.td_api.login_status:
                raise ReadbackError("NOT_LOGGED_IN")
            self.td_api.reqid += 1
            request_id = self.td_api.reqid
            collect.request(section, request_id)
            arguments = {"BrokerID": self.td_api.brokerid, "InvestorID": self.td_api.userid}
            if section == "account":
                arguments["CurrencyID"] = "CNY"
            code = getattr(self.td_api, QUERY_METHODS[section])(arguments, request_id)
            self.query_code = code
            if query_diagnostics:
                _query_diagnostic("submitted", section=section, request_id=request_id, return_code=code)
            if code != 0:
                raise ReadbackError("NATIVE_QUERY_REJECTED")

        def previous_statement(self, day: date, stop: Flag) -> dict:
            with self.fence_lock:
                self._require_pilot()
                if type(day) is not date or day.isoformat() >= self.pilot_day or overflow.is_set():
                    raise ReadbackError("SIMNOW_STATEMENT_UNPROVEN")
                fence = self.fence
            proof = self.statements.query(self.td_api, day, stop, QUERY_TIMEOUT)
            with self.fence_lock:
                self._require_pilot()
                self.check_fence(fence)
                if stop.is_set() or overflow.is_set():
                    raise ReadbackError("SIMNOW_STATEMENT_UNPROVEN")
                return proof

        def pilot_settlement(self, *, confirm=False):
            self._require_pilot()
            td = self.td_api
            td.reqid += 1
            send = td.reqSettlementInfoConfirm if confirm else td.reqQrySettlementInfoConfirm
            code = send({"BrokerID": td.brokerid, "InvestorID": td.userid}, td.reqid)
            if code != 0:
                raise ReadbackError("SUBING_SIMNOW_SETTLEMENT_REQUEST_REJECTED")
            return td.reqid

        def pilot_instrument(self):
            self._require_pilot()
            td = self.td_api
            td.reqid += 1
            code = td.reqQryInstrument({"InstrumentID": subing_contract.lower(), "ExchangeID": "DCE"}, td.reqid)
            if code != 0:
                raise ReadbackError("SUBING_SIMNOW_INSTRUMENT_REQUEST_REJECTED")
            return td.reqid

        def bind_pilot_volume(self, day, volume):
            with self.fence_lock:
                self._require_pilot()
                if self.pilot_day != day:
                    raise ReadbackError("SUBING_SIMNOW_CABINET_DAY_MISMATCH")
                self.pilot_volume = volume

        def pilot_identity(self, day, excluded=()):
            self._require_pilot()
            td = self.td_api
            if not self.settled or self.pilot_day != day or td.order_ref >= 10**12 - 1:
                raise ReadbackError("SUBING_SIMNOW_EXECUTION_NOT_READY")
            prefix = f"{day}:DCE:{td.frontid}:{td.sessionid}:"
            reference = td.order_ref + 1
            while prefix + str(reference) in excluded:
                reference += 1
            if reference >= 10**12:
                raise ReadbackError("SUBING_SIMNOW_ORDER_REF_EXHAUSTED")
            return prefix + str(reference)

        def pilot_rejection(self, data, error, reqid):
            td = self.td_api
            request = self.pilot_request
            code = error.get("ErrorID")
            if (request is not None and type(code) is int and code != 0
                    and (reqid is None or reqid == request[0])
                    and data.get("InvestorID") == td.userid and data.get("BrokerID") == td.brokerid
                    and data.get("InstrumentID", "").upper() == subing_contract
                    and data.get("OrderRef", "").strip() == request[1].split(":")[-1]):
                self.emit("order_rejected", request[1], code)

        def submit_pilot(self, action, day, fence, excluded=(), *, stop=None):
            from decimal import Decimal
            from vnpy.trader.constant import Direction, Offset, OrderType
            from vnpy_ctp.gateway.ctp_gateway import (
                DIRECTION_VT2CTP, OFFSET_VT2CTP, ORDERTYPE_VT2CTP,
                THOST_FTDC_CC_Immediately, THOST_FTDC_FCC_NotForceClose, THOST_FTDC_HF_Speculation,
            )
            from subing_simnow import order_direction

            with self.fence_lock:
                td = self.td_api
                if self.fence != fence or not td.front_open or not td.login_status or not self.settled:
                    raise PilotUnsent("SUBING_SIMNOW_EXECUTION_FENCE_CHANGED")
                if action["native_id"] != self.pilot_identity(day, excluded) or action["contract"] != subing_contract:
                    raise PilotUnsent("SUBING_SIMNOW_EXECUTION_IDENTITY_CHANGED")
                price = Decimal(action["price"])
                if not price.is_finite() or price <= 0 or Decimal(str(float(price))) != price:
                    raise PilotUnsent("SUBING_SIMNOW_LIMIT_PRICE_INVALID")
                quantity = action.get("quantity")
                volume = self.pilot_volume
                if (volume is None or type(quantity) is not int
                        or not volume.minimum <= quantity <= volume.maximum
                        or (action["kind"] == "OPEN" and quantity != volume.minimum)):
                    raise PilotUnsent("SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN")
                direction = Direction.LONG if order_direction(action) == "LONG" else Direction.SHORT
                offset = {"OPEN": Offset.OPEN, "CLOSE": Offset.CLOSE}[action["offset"]]
                order_type = OrderType.FAK if quantity == 1 else OrderType.FOK
                price_type, time_condition, volume_condition = ORDERTYPE_VT2CTP[order_type]
                reference = int(action["native_id"].split(":")[-1])
                request = {
                    "InstrumentID": subing_contract.lower(), "ExchangeID": "DCE", "LimitPrice": float(price),
                    "VolumeTotalOriginal": quantity, "OrderPriceType": price_type, "Direction": DIRECTION_VT2CTP[direction],
                    "CombOffsetFlag": OFFSET_VT2CTP[offset], "OrderRef": str(reference), "InvestorID": td.userid,
                    "UserID": td.userid, "BrokerID": td.brokerid, "CombHedgeFlag": THOST_FTDC_HF_Speculation,
                    "ContingentCondition": THOST_FTDC_CC_Immediately, "ForceCloseReason": THOST_FTDC_FCC_NotForceClose,
                    "IsAutoSuspend": 0, "TimeCondition": time_condition, "VolumeCondition": volume_condition,
                    "MinVolume": 1,
                }
                if stop is not None and stop.is_set():
                    raise PilotUnsent("SUBING_SIMNOW_STOPPED_UNSENT")
                td.order_ref = reference
                td.reqid += 1
                self.pilot_request = (td.reqid, action["native_id"])
                if td.reqOrderInsert(request, td.reqid) != 0:
                    raise ReadbackError("SUBING_SIMNOW_SUBMISSION_UNPROVEN")

        def _require_pilot(self):
            if not subing_contract or not self.td_api.front_open or not self.td_api.login_status:
                raise ReadbackError("SUBING_SIMNOW_EXECUTION_NOT_READY")

        def write_log(self, msg):
            pass

        def send_order(self, req):
            raise ReadbackError("OBSERVER_READ_ONLY")

        def cancel_order(self, req):
            raise ReadbackError("OBSERVER_READ_ONLY")

        def close(self):
            self.td_api.close()

    def forward(event):
        try:
            messages.put_nowait(event.data)
        except Full:
            overflow.set()

    SETTINGS["log.active"] = False
    SETTINGS["log.file"] = False
    events = EventEngine()
    events.register(EVENT, forward)
    engine = MainEngine(events)
    return engine, engine.add_gateway(ObservationGateway, "SIMNOW_OBSERVER")


def observe(config: ObserverConfig, writer: Writer, stop: Flag, *, verify: bool = False, query_diagnostics: bool = False):
    state = Readback()
    retry_index = 0
    verified = False

    def readback_published():
        nonlocal retry_index
        retry_index = 0

    try:
        while not stop.is_set():
            try:
                verified = _observe_connection(config, writer, stop, state, readback_published,
                                               verify=verify, query_diagnostics=query_diagnostics)
                break
            except _ConnectionRejected as exc:
                if verify:
                    raise
                # A rejected login cannot support any part of an account snapshot.
                state.disconnect()
                reason = "NATIVE_AUTH_NOT_READY" if exc.not_ready else exc.stage
                writer.failed_readback(state.failure(reason, datetime.now(UTC)))
                if not exc.not_ready:
                    raise
                delay = AUTH_RETRY_DELAYS[retry_index]
                retry_index = min(retry_index + 1, len(AUTH_RETRY_DELAYS) - 1)
                print(f"SIMULATION_OBSERVER_RETRY reason={reason} code={exc.code} delay_seconds={delay}",
                      file=sys.stderr, flush=True)
                if stop.wait(delay):
                    break
    except (ReadbackError, ValueError):
        writer.status("OBSERVER_FAILED")
        raise
    writer.status("STOPPED")
    if verify and not verified:
        raise ReadbackError("VERIFICATION_INTERRUPTED")


def _observe_connection(config: ObserverConfig, writer: Writer, stop: Flag, state: Readback,
                        readback_published: Callable[[], None], *, verify: bool, query_diagnostics: bool) -> bool:
    messages = Queue(maxsize=8192)
    overflow = Flag()
    gateway_options = {"query_diagnostics": True} if query_diagnostics else {}
    engine, gateway = build_gateway(messages, overflow, single_connection=verify, **gateway_options)
    next_action = monotonic()
    last_query = float("-inf")
    up_to_date = False
    front_connected = False
    first_round = None
    first_snapshot = None
    deadline = monotonic() + VERIFY_TIMEOUT if verify else None

    try:
        gateway.connect(config)
        while not stop.is_set():
            if deadline is not None and monotonic() >= deadline:
                code = ("NATIVE_FRONT_TIMEOUT" if not front_connected else
                        "NATIVE_LOGIN_TIMEOUT" if state.day is None else "NATIVE_READBACK_TIMEOUT")
                if state.started is not None:
                    writer.failed_readback(state.failure(code, datetime.now(UTC)))
                raise ReadbackError(code)
            try:
                message = messages.get(timeout=0.25)
            except Empty:
                message = ()
            if overflow.is_set():
                if state.started is not None:
                    writer.failed_readback(state.failure("NATIVE_EVENT_OVERFLOW", datetime.now(UTC)))
                raise ReadbackError("NATIVE_EVENT_OVERFLOW")

            match message:
                case ("front_connected",):
                    front_connected = True
                case ("login", day):
                    state.login(state.generation + 1, day)
                    writer.status("RECONCILING")
                    up_to_date = False
                    next_action = monotonic()
                case ("login_failed", stage, code):
                    raise _ConnectionRejected(stage, code)
                case ("disconnected", reason):
                    if state.started is not None:
                        writer.failed_readback(state.failure("NATIVE_DISCONNECTED", datetime.now(UTC)))
                    if verify:
                        raise ReadbackError(f"NATIVE_DISCONNECTED code={reason if reason is not None else 0}")
                    state.disconnect()
                    writer.status("DISCONNECTED")
                    up_to_date = False
                case ("changed",):
                    state.changed()
                    if up_to_date:
                        writer.status("RECONCILING")
                        up_to_date = False
                    if state.started is None:
                        next_action = monotonic()
                case ("response_error", reqid, code, last):
                    pending = state.pending
                    matched = pending is not None and pending[1] == reqid
                    if query_diagnostics:
                        _query_diagnostic("response_error", request_id=reqid, native_code=code,
                                          matched=matched, last=last)
                    if matched:
                        writer.failed_readback(state.failure("NATIVE_QUERY_FAILED", datetime.now(UTC)))
                        if verify:
                            raise ReadbackError(f"NATIVE_QUERY_FAILED section={pending[0]} code={code}")
                        up_to_date = False
                        state.discard()
                        next_action = monotonic() + SAMPLE_INTERVAL
                case ("reply", section, reqid, data, code, last, fence, observed_at):
                    if query_diagnostics and (last or code or state.pending != (section, reqid)):
                        matched = state.pending == (section, reqid)
                        _query_diagnostic("reply", section=section, request_id=reqid, native_code=code,
                                          matched=matched, last=last,
                                          elapsed_ms=round((monotonic() - last_query) * 1000) if matched else None)
                    try:
                        complete = state.reply(section, reqid, data, code, last)
                        if complete and section == "fills":
                            snapshot = state.complete(config.user, observed_at)
                            if verify:
                                gateway.check_fence(fence)
                                round_facts = {key: snapshot[key] for key in
                                               ("account", "trading_day", "generation", "watermark")}
                                for key in ("positions", "orders", "fills"):
                                    round_facts[key] = {row["id"]: row for row in snapshot[key]}
                                if first_round is not None:
                                    if first_round != round_facts:
                                        raise ReadbackError("NATIVE_ROUNDS_DIFFER")
                                    if not gateway.publish(writer, (first_snapshot, snapshot), fence):
                                        raise ReadbackError("NATIVE_FENCE_CHANGED")
                                    return True
                                first_round = round_facts
                                first_snapshot = snapshot
                            else:
                                up_to_date = gateway.publish(writer, (snapshot,), fence)
                                if up_to_date:
                                    readback_published()
                                else:
                                    writer.status("RECONCILING")
                            state.discard()
                            next_action = monotonic() + (VERIFY_INTERVAL if verify else SAMPLE_INTERVAL)
                        elif complete:
                            next_action = last_query + QUERY_INTERVAL
                    except ReadbackError as exc:
                        reason = str(exc) if str(exc) in {"SIMULATION_FILL_LINK_UNVERIFIED", "READBACK_CHANGED",
                            "NATIVE_QUERY_FAILED", "NATIVE_FACT_CONFLICT", "RETAINED_FILL_CONFLICT",
                            "RETAINED_ORDER_REGRESSION"} else "NATIVE_READBACK_UNVERIFIED"
                        writer.failed_readback(state.failure(reason, datetime.now(UTC)))
                        if verify:
                            if code and type(code) is int:
                                raise ReadbackError(f"NATIVE_QUERY_FAILED section={section} code={code}") from None
                            raise
                        up_to_date = False
                        state.discard()
                        next_action = monotonic() + SAMPLE_INTERVAL

            if state.day is None or monotonic() < next_action or not messages.empty():
                continue
            if state.pending:
                if query_diagnostics:
                    _query_diagnostic("timeout", section=state.pending[0], request_id=state.pending[1],
                                      elapsed_ms=round((monotonic() - last_query) * 1000))
                writer.failed_readback(state.failure("NATIVE_QUERY_TIMEOUT", datetime.now(UTC)))
                if verify:
                    raise ReadbackError(f"NATIVE_QUERY_TIMEOUT section={state.pending[0]}")
                up_to_date = False
                state.discard()
                next_action = monotonic() + SAMPLE_INTERVAL
                continue
            if monotonic() < last_query + QUERY_INTERVAL:
                continue
            if state.started is None:
                state.begin(datetime.now(UTC))
            try:
                last_query = monotonic()
                gateway.query(SECTIONS[len(state.rows)], state)
                next_action = last_query + QUERY_TIMEOUT
            except ReadbackError:
                writer.failed_readback(state.failure("NATIVE_QUERY_SUBMISSION_FAILED", datetime.now(UTC)))
                if verify:
                    raise
                up_to_date = False
                state.discard()
                next_action = monotonic() + SAMPLE_INTERVAL
    finally:
        engine.close()
    return False


def _private_directory(path: Path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("PRIVATE_WORKDIR_REQUIRED")


@contextmanager
def claim_workdir(path: Path, alias: str):
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError("PRIVATE_WORKDIR_REQUIRED")
    _private_directory(path)
    lock = path / ".simulation-owner"
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("PRIVATE_WORKDIR_REQUIRED")
        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        owner = file.read(64).strip()
        if owner and owner != alias:
            raise ReadbackError("WORKDIR_ACCOUNT_CONFLICT")
        if not owner:
            file.seek(0)
            file.write(alias + "\n")
            file.flush()
            os.fsync(file.fileno())
        vntrader = path / ".vntrader"
        flow = vntrader / "simnow_observer"
        for directory in (vntrader, flow):
            directory.mkdir(mode=0o700, exist_ok=True)
            _private_directory(directory)
        previous = Path.cwd()
        os.chdir(path)
        try:
            yield
        finally:
            os.chdir(previous)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--observe", action="store_true")
    mode.add_argument("--preflight", action="store_true", help="validate runtime, locks and account storage without connecting to CTP")
    parser.add_argument("--verify", action="store_true", help="require two matching readbacks in one bounded connection")
    parser.add_argument("--query-diagnostics", action="store_true", help="record native request tracing without account data")
    parser.add_argument("--account-config", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--writer-dsn-file", type=Path)
    args = parser.parse_args()
    if args.preflight and not args.writer_dsn_file:
        parser.error("--preflight requires --writer-dsn-file")
    try:
        config = read_config(args.account_config)
        if version("vnpy") != "4.4.0" or version("vnpy-ctp") != "6.7.7.2":
            raise ReadbackError("NATIVE_RUNTIME_VERSION_MISMATCH")
        from vnpy_ctp.api import TdApi

        if not callable(getattr(TdApi, "reqQryTradingAccount", None)):
            raise ReadbackError("NATIVE_RUNTIME_VERSION_MISMATCH")
        if args.writer_dsn_file and not args.writer_dsn_file.is_absolute():
            raise ReadbackError("PRIVATE_CONFIG_REQUIRED")
        dsn = (read_private_settings_content(args.writer_dsn_file).decode().strip()
               if args.writer_dsn_file else os.environ["GUIYI_SIMULATION_WRITER_DSN"])
        stop = Flag()
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        with global_account_lock(config.account_id), claim_workdir(args.workdir, config.alias):
            if args.writer_dsn_file:
                from app.api.workstation_settings import PROFILE, READER, profile
                from app.runtime_handover import runtime_directory

                reader_dsn = profile(runtime_directory() / PROFILE)[0][READER]
                preflight_writer(dsn, reader_dsn, config)
            if args.preflight:
                print("SIMNOW_READ_ONLY_PREFLIGHT_OK")
                return 0
            with Writer.claim(dsn, config, registered_only=args.writer_dsn_file is not None) as writer:
                observe(config, writer, stop, verify=args.verify, query_diagnostics=args.query_diagnostics)
        if args.verify:
            print("SIMNOW_READBACK_VERIFIED rounds=2")
    except ReadbackError as exc:
        print(f"SIMULATION_OBSERVER_UNAVAILABLE reason={exc}", file=sys.stderr)
        return 1
    except (ImportError, KeyError, OSError, ValueError, psycopg.Error):
        parser.exit(1, "SIMULATION_OBSERVER_UNAVAILABLE\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

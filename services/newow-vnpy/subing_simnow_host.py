"""Foreground SimNow JM pilot. The normal observer remains read-only."""

import argparse
from contextlib import nullcontext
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
from time import monotonic
from zoneinfo import ZoneInfo

import psycopg
from sqlalchemy.exc import SQLAlchemyError

from app.api.workstation_settings import PROFILE, READER, profile
from app.private_settings import read_private_settings_content
from app.runtime_handover import runtime_directory
from app.subing_portfolio_journal import source_hashes
from app.simulation_center.config import read_config
from app.simulation_center.readback import Readback, ReadbackError, SECTIONS
from app.simulation_center.store import Writer, preflight_writer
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
from subing_simnow import Ledger, MAX_AGE, Pilot, PilotError, VERSION, verify_baseline
from subing_simnow_market import MarketDay

SHANGHAI = ZoneInfo("Asia/Shanghai")
ALIAS = "simnow-first"
EFFECTIVE_DAY = date(2026, 12, 8)
SAMPLE_INTERVAL = timedelta(seconds=10)
UNKNOWN_ORDER_TIMEOUT = timedelta(seconds=35)


class Cabinet:
    def __init__(self, gateway, messages, overflow, stop, day, config, pilot):
        self.gateway, self.messages, self.overflow = gateway, messages, overflow
        self.stop, self.day, self.config, self.pilot = stop, day, config, pilot
        self.query_after = monotonic()
        self.state = Readback()

    def receive(self, timeout):
        if self.stop.is_set() or self.overflow.is_set():
            raise PilotError("SUBING_SIMNOW_SESSION_INTERRUPTED")
        try:
            message = self.messages.get(timeout=timeout)
        except Empty:
            return ()
        match message:
            case ("disconnected", _) | ("login_failed", _, _):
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
                self.state.login(1, message[1])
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
                            == self.pilot.identity["contract"]
                            and row["ExchangeID"] == "DCE"
                            and row["IsTrading"] == 1
                            and row["MinLimitOrderVolume"] == 1
                            and row["MaxLimitOrderVolume"] >= 1
                            and row["VolumeMultiple"] > 0
                            and Decimal(str(row["PriceTick"])) > 0
                        ):
                            return row
                        break
                case ("response_error", reqid, _, _) if reqid == request:
                    break
        raise PilotError("SUBING_SIMNOW_INSTRUMENT_UNPROVEN")

    def sample(self):
        self.state.begin(datetime.now(UTC))
        for section in SECTIONS:
            while monotonic() < self.query_after:
                self.receive(0.05)
            self.gateway.query(section, self.state)
            self.query_after = monotonic() + QUERY_INTERVAL
            deadline = monotonic() + QUERY_TIMEOUT
            while monotonic() < deadline:
                message = self.receive(0.25)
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
                        if self.state.reply(kind, request, data, error, last):
                            break
                    case ("response_error", request, _, _) if self.state.pending == (
                        section,
                        request,
                    ):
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
        first, first_fence = self.sample()
        second, fence = self.sample()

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


def run_session(
    cabinet, writer, pilot, market, registry, expected_balance, *, capture=False
):
    cabinet.login()
    first, second = cabinet.stable_sample()
    if pilot is None or pilot.baseline is None:
        verify_baseline(second, EFFECTIVE_DAY, expected_balance)
    writer.publish(first, second)
    if pilot is None:
        print("SUBING_SIMNOW_RESET_VERIFIED", flush=True)
        return
    pilot.start(second)
    pilot.begin_market_day(market, second)
    if not pilot.cabinet(second):
        raise PilotError("SUBING_SIMNOW_UNKNOWN_ORDER")
    if pilot.finished_day == str(market.day):
        raise PilotError("SUBING_SIMNOW_TRADING_DAY_ALREADY_CLOSED")
    cabinet.settle()
    instrument = cabinet.instrument()
    after = datetime.fromisoformat(pilot.baseline["observed_at"])
    if pilot.latest:
        after = max(after, datetime.fromisoformat(pilot.latest["technical"]["at"]))
    print(f"SUBING_SIMNOW_EXECUTION_STARTED {market.contract}", flush=True)
    while not cabinet.stop.is_set():
        try:
            sample, fence = cabinet.sample()
        except ReadbackError as exc:
            if str(exc) in {"READBACK_CHANGED", "NATIVE_FENCE_CHANGED"}:
                if (
                    not pilot.claim
                    or datetime.now(UTC)
                    - datetime.fromisoformat(pilot.claim["claimed_at"])
                    <= UNKNOWN_ORDER_TIMEOUT
                ):
                    continue
                raise PilotError("SUBING_SIMNOW_UNKNOWN_ORDER") from None
            raise
        writer.publish(sample)
        if not pilot.cabinet(sample):
            if (
                datetime.now(UTC) - datetime.fromisoformat(pilot.claim["claimed_at"])
                > UNKNOWN_ORDER_TIMEOUT
            ):
                raise PilotError("SUBING_SIMNOW_UNKNOWN_ORDER")
            continue
        now = datetime.now(UTC)
        for body in market.poll(now, after, registry, capture=capture):
            terms = body["execution"]["facts"]
            if Decimal(terms["tick_size"]) != Decimal(
                str(instrument["PriceTick"])
            ) or Decimal(terms["multiplier"]) != Decimal(instrument["VolumeMultiple"]):
                raise PilotError("SUBING_SIMNOW_INSTRUMENT_CONFLICT")
            pilot.observe(body, sample, datetime.now(UTC))
        now = datetime.now(UTC)
        if now >= datetime.fromisoformat(
            market.context["day_end"]
        ) and market.index == len(market.minutes):
            pilot.record(
                "day_end", {"day": str(market.day)}, key=f"day-end:{market.day}"
            )
            return
        if market.active(now):
            action = pilot.prepare(sample, now)
            if action:
                action["native_id"] = cabinet.gateway.pilot_identity(
                    str(market.day), pilot.unsent_orders
                )
                pilot.record("claim", action, key=f"claim:{action['decision_id']}")
                sent_at = datetime.now(UTC)
                try:
                    if (
                        not market.active(sent_at)
                        or sent_at - datetime.fromisoformat(action["bar_end"]) > MAX_AGE
                        or sent_at - datetime.fromisoformat(sample["observed_at"])
                        > MAX_AGE
                    ):
                        raise PilotUnsent("SUBING_SIMNOW_CLAIM_EXPIRED_UNSENT")
                    cabinet.gateway.submit_pilot(
                        action, str(market.day), fence, pilot.unsent_orders
                    )
                except PilotUnsent as exc:
                    pilot.resolve(datetime.now(UTC), unsent=str(exc))
                continue
        until = datetime.fromisoformat(sample["observed_at"]) + SAMPLE_INTERVAL
        while datetime.now(UTC) < until and not cabinet.stop.is_set():
            if cabinet.receive(0.25):
                break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--market-check", action="store_true")
    modes.add_argument("--verify-reset", action="store_true")
    modes.add_argument("--run", action="store_true")
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--expected-balance", type=Decimal)
    parser.add_argument("--account-config", type=Path)
    parser.add_argument("--writer-dsn-file", type=Path)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument(
        "--facts-registry",
        type=Path,
        default=runtime_directory() / "subing-paper" / "facts",
    )
    parser.add_argument("--capture-facts", action="store_true")
    args = parser.parse_args()
    if not args.market_check and (
        args.expected_balance is None
        or not args.expected_balance.is_finite()
        or args.expected_balance <= 0
        or not args.account_config
        or not args.writer_dsn_file
        or not args.workdir
    ):
        parser.error(
            "a positive expected balance and private account, writer and workdir paths are required"
        )
    try:
        now = datetime.now(UTC)
        if not args.market_check and (
            now.astimezone(SHANGHAI).date() < EFFECTIVE_DAY or args.day < EFFECTIVE_DAY
        ):
            raise PilotError("SUBING_SIMNOW_EFFECTIVE_DAY_NOT_CURRENT")
        if args.verify_reset:
            # The cabinet reset can be checked even if the Market prerequisites are missing.
            market = SimpleNamespace(day=args.day, contract=None)
        else:
            market = MarketDay(args.day)
        if args.market_check:
            print(f"SUBING_SIMNOW_MARKET_INPUTS_READY {market.contract}")
            return 0
        if args.verify_reset and (
            args.day != EFFECTIVE_DAY
            or now.astimezone(SHANGHAI).date() != EFFECTIVE_DAY
        ):
            raise PilotError("SUBING_SIMNOW_EFFECTIVE_DAY_NOT_CURRENT")
        if args.run and not datetime.fromisoformat(
            market.context["first_open"]
        ) <= datetime.now(UTC) < datetime.fromisoformat(market.context["day_end"]):
            raise PilotError("SUBING_SIMNOW_MARKET_DAY_NOT_CURRENT")
        if version("vnpy") != "4.4.0" or version("vnpy-ctp") != "6.7.7.2":
            raise PilotError("SUBING_SIMNOW_NATIVE_SDK_UNPROVEN")
        if not args.writer_dsn_file.is_absolute():
            raise PilotError("SUBING_SIMNOW_PRIVATE_WRITER_REQUIRED")
        config = read_config(args.account_config)
        if config.alias != ALIAS or config.deployment is not None:
            raise PilotError("SUBING_SIMNOW_ACCOUNT_NOT_DEDICATED")
        dsn = read_private_settings_content(args.writer_dsn_file).decode().strip()
        reader_dsn = profile(runtime_directory() / PROFILE)[0][READER]
        stop, overflow, messages = Event(), Event(), Queue(maxsize=8192)
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        code = source_hashes() if args.run else {}
        for name in (
            "subing_simnow.py",
            "subing_simnow_host.py",
            "subing_simnow_market.py",
            "simulation_observer.py",
        ):
            code[name] = sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        identity = dict(
            version=VERSION,
            run_id=f"{VERSION}:{EFFECTIVE_DAY}",
            day=str(EFFECTIVE_DAY),
            account_key=_digest(config.account_id),
            contract=market.contract,
            code=_digest(code),
            balance=format(args.expected_balance.normalize(), "f"),
        )
        with (
            global_account_lock(config.account_id),
            claim_workdir(args.workdir, config.alias),
        ):
            preflight_writer(dsn, reader_dsn, config)
            with (
                Ledger(args.workdir / "subing-simnow.sqlite3")
                if args.run
                else nullcontext()
            ) as ledger:
                pilot = Pilot(ledger, identity) if args.run else None
                engine, gateway = build_gateway(
                    messages,
                    overflow,
                    single_connection=True,
                    subing_contract=market.contract,
                )
                try:
                    with Writer.claim(dsn, config, registered_only=True) as writer:
                        writer.status("RECONCILING")
                        try:
                            cabinet = Cabinet(
                                gateway,
                                messages,
                                overflow,
                                stop,
                                args.day,
                                config,
                                pilot,
                            )
                            run_session(
                                cabinet,
                                writer,
                                pilot,
                                market,
                                args.facts_registry,
                                args.expected_balance,
                                capture=args.capture_facts,
                            )
                        except Exception:
                            writer.status("OBSERVER_FAILED")
                            raise
                        writer.status("STOPPED")
                finally:
                    engine.close()
    except (PilotError, ReadbackError) as exc:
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

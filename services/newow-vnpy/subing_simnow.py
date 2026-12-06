"""One-lot SuBing execution against reconciled SimNow cabinet facts."""

from datetime import datetime, timedelta
from decimal import Decimal as D
import json
import os
import sqlite3
import stat

from app.subing_model.account import decode_execution
from guiyi_quant.subing_decision import (
    REGIME_PROFILE,
    _wire,
    candidate_side,
    direction_sign,
)
from guiyi_quant.subing_one_lot import (
    EXPANDED_PORTFOLIO_PRODUCTS,
    build_engine,
    planned_loss,
    portfolio_policy,
)
from guiyi_quant.subing_one_lot.portfolio import required_margin

VERSION = "subing_jm_simnow_fak_v1"
EXCHANGE = "DCE"
PRODUCT = "jm"
POLICY = portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS)
MAX_AGE = timedelta(seconds=25)
TERMINAL_CANCEL = {"4", "5"}


class PilotError(ValueError):
    pass


class Ledger:
    """Private single-owner journal. Persist the claim before any cabinet I/O."""

    def __init__(self, path):
        fd = os.open(path, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise PilotError("SUBING_SIMNOW_PRIVATE_LEDGER_REQUIRED")
        finally:
            os.close(fd)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS events (
            sequence INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, identity TEXT UNIQUE
        )""")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def events(self):
        for kind, payload in self.db.execute(
            "SELECT kind, payload FROM events ORDER BY sequence"
        ):
            yield kind, json.loads(payload)

    def append(self, kind, payload, *, key=None):
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO events(kind, payload, identity) VALUES (?, ?, ?)",
                    (kind, json.dumps(_wire(payload), sort_keys=True), key),
                )
        except sqlite3.IntegrityError:
            raise PilotError("SUBING_SIMNOW_DUPLICATE_CLAIM") from None


def verify_baseline(sample, day, balance):
    funds = sample["account"]
    if (
        sample["trading_day"] != str(day)
        or not balance.is_finite()
        or balance <= 0
        or any(D(funds[key]) != balance for key in ("equity", "available"))
        or any(D(funds[key]) != 0 for key in ("margin", "frozen_margin", "frozen_fee"))
        or any(row["quantity"] or row["frozen"] for row in sample["positions"])
        or sample["orders"]
        or sample["fills"]
    ):
        raise PilotError("SUBING_SIMNOW_BASELINE_UNPROVEN")


def order_direction(action):
    return (
        action["side"]
        if action["kind"] == "OPEN"
        else ("SHORT" if action["side"] == "LONG" else "LONG")
    )


def reconcile(sample, action, rejected):
    """Return one native fill, an authoritative no-fill, or unresolved."""
    order = next(
        (row for row in sample["orders"] if row["id"] == action["native_id"]), None
    )
    if order is None:
        return False if action["native_id"] in rejected else None
    if (
        order["exchange"],
        order["contract"],
        order["direction"],
        order["offset"],
        order["quantity"],
    ) != (
        EXCHANGE,
        action["contract"],
        order_direction(action),
        action["offset"],
        1,
    ) or D(order["price"]) != D(action["price"]):
        raise PilotError("SUBING_SIMNOW_ORDER_CONFLICT")
    if order["status"] in TERMINAL_CANCEL and order["filled"] == 0:
        return False
    if order["status"] != "0" or order["filled"] != 1 or not order["system_id"]:
        return None
    fills = [fill for fill in sample["fills"] if fill["order_id"] == order["id"]]
    if not fills:
        return None
    if len(fills) != 1:
        raise PilotError("SUBING_SIMNOW_FILL_CONFLICT")
    fill = fills[0]
    bound = D(action["price"])
    price = D(fill["price"])
    claim_floor = datetime.fromisoformat(action["claimed_at"]).replace(microsecond=0)
    if (
        (
            fill["exchange"],
            fill["contract"],
            fill["direction"],
            fill["offset"],
            fill["quantity"],
        )
        != (EXCHANGE, action["contract"], order_direction(action), action["offset"], 1)
        or (price > bound if order["direction"] == "LONG" else price < bound)
        or not claim_floor
        <= datetime.fromisoformat(fill["occurred_at"])
        <= datetime.fromisoformat(sample["observed_at"])
    ):
        raise PilotError("SUBING_SIMNOW_FILL_CONFLICT")
    return fill


class Pilot:
    def __init__(self, ledger, identity):
        self.ledger = ledger
        self.identity = identity
        self.baseline = self.model = self.claim = self.latest = self.finished_day = (
            self.halt
        ) = None
        self.day_equity = {}
        self.bars, self.schedule, self.structures = {}, {}, {}
        self.known_orders, self.known_fills, self.rejected = set(), set(), {}
        self.settlement_attempts, self.unsent_orders = set(), set()
        self.knowledge_floor = None
        for kind, payload in ledger.events():
            self._apply(kind, payload)

    def _apply(self, kind, payload):
        if kind == "baseline":
            if self.baseline is not None or payload["identity"] != self.identity:
                raise PilotError("SUBING_SIMNOW_RUN_IDENTITY_CHANGED")
            day = datetime.fromisoformat(self.identity["day"]).date()
            verify_baseline(payload["sample"], day, D(self.identity["balance"]))
            self.baseline = payload["sample"]
            self.day_equity[str(day)] = D(self.baseline["account"]["equity"])
        elif kind == "settlement_claim":
            self.settlement_attempts.add(payload["day"])
        elif kind == "day_start":
            self.day_equity[payload["day"]] = D(payload["previous_balance"])
        elif kind == "day_end":
            self.finished_day = payload["day"]
        elif kind == "observe":
            execution = decode_execution(payload["execution"])
            bar = execution.bar
            if (
                bar.physical_contract != self.identity["contract"]
                or str(bar.trading_day) not in self.day_equity
            ):
                raise PilotError("SUBING_SIMNOW_INPUT_IDENTITY_CHANGED")
            self.bars[bar.bar_end] = execution
            self.structures[bar.bar_end.isoformat()] = payload["structure"]
            self.schedule[str(bar.trading_day)] = payload["schedule"]
            if self.model is None:
                _, model, _ = build_engine(
                    self.bars,
                    self.schedule,
                    structures=self.structures,
                    execution_model="completed_close",
                    portfolio=True,
                    portfolio_products=EXPANDED_PORTFOLIO_PRODUCTS,
                )
                self.model = model(
                    bar.physical_contract,
                    self.identity["run_id"],
                    regime_research_profile=REGIME_PROFILE,
                )
                if self.model.regime != "UNKNOWN":
                    self.model.regime_since = datetime.fromisoformat(
                        payload["schedule"]["first_open"]
                    )
            self.model.apply(payload["technical"])
            self.latest = payload
        elif kind == "claim":
            if (
                self.claim is not None
                or payload["native_id"] in self.known_orders
                or self.model.pending is None
                or self.model.pending["decision_id"] != payload["decision_id"]
            ):
                raise PilotError("SUBING_SIMNOW_CLAIM_CONFLICT")
            self.claim = payload
            self.known_orders.add(payload["native_id"])
        elif kind == "reject":
            if self.claim is None or self.claim["native_id"] != payload["native_id"]:
                raise PilotError("SUBING_SIMNOW_REJECT_CONFLICT")
            self.rejected[payload["native_id"]] = payload
        elif kind == "halt":
            self.halt = payload["reason"]
        elif kind == "resolution":
            ack = payload["ack"]
            at = datetime.fromisoformat(ack["at"])
            fill = payload["fill"]
            if fill is not None:
                self.bars[at] = decode_execution(self.latest["execution"])
            self.model.apply(ack)
            if fill is not None:
                self.known_fills.add(fill["id"])
            self.knowledge_floor = datetime.fromisoformat(payload["known_at"])
            if payload.get("unsent"):
                self.unsent_orders.add(self.claim["native_id"])
            self.claim = None
        else:
            raise PilotError("SUBING_SIMNOW_LEDGER_EVENT_INVALID")

    def record(self, kind, payload, *, key=None):
        self._apply(kind, payload)
        self.ledger.append(kind, payload, key=key)

    def start(self, sample):
        if self.halt:
            raise PilotError(self.halt)
        if self.baseline is None:
            self.record(
                "baseline",
                {"identity": self.identity, "sample": sample},
                key="baseline",
            )

    def position_matches(self, sample, expected):
        active = [
            row for row in sample["positions"] if row["quantity"] or row["frozen"]
        ]
        if expected is None:
            return not active
        return (
            len(active) == 1
            and active[0]["exchange"] == EXCHANGE
            and active[0]["contract"] == self.identity["contract"]
            and active[0]["direction"] == expected
            and active[0]["hedge_flag"] == "1"
            and active[0]["quantity"] == 1
            and active[0]["frozen"] == 0
        )

    def begin_market_day(self, market, sample):
        day = str(market.day)
        if day not in self.day_equity:
            if self.claim or self.finished_day != market.context["previous"]:
                raise PilotError("SUBING_SIMNOW_PREVIOUS_DAY_UNRESOLVED")
            funds = sample["account"]
            if D(funds["deposits"]) or D(funds["withdrawals"]):
                raise PilotError("SUBING_SIMNOW_EXTERNAL_FUNDS_CHANGED")
            self.record(
                "day_start",
                {"day": day, "previous_balance": funds["previous_balance"]},
                key=f"day-start:{day}",
            )

    def cabinet(self, sample):
        if sample["trading_day"] not in self.day_equity:
            raise PilotError("SUBING_SIMNOW_TRADING_DAY_CHANGED")
        if (
            self.claim
            and self.claim["native_id"].split(":", 1)[0] != sample["trading_day"]
        ):
            raise PilotError("SUBING_SIMNOW_UNKNOWN_ORDER")
        if any(
            row["id"] not in self.known_orders or row["id"] in self.unsent_orders
            for row in sample["orders"]
        ):
            raise PilotError("SUBING_SIMNOW_FOREIGN_ORDER")
        working = [
            row
            for row in sample["orders"]
            if row["status"] not in {"0", *TERMINAL_CANCEL}
        ]
        if any(
            not self.claim or row["id"] != self.claim["native_id"] for row in working
        ):
            raise PilotError("SUBING_SIMNOW_UNEXPECTED_WORKING_ORDER")
        if sample["trading_day"] == self.baseline["trading_day"]:
            if any(
                D(sample["account"][key]) != D(self.baseline["account"][key])
                for key in ("deposits", "withdrawals")
            ):
                raise PilotError("SUBING_SIMNOW_EXTERNAL_FUNDS_CHANGED")
        elif any(D(sample["account"][key]) for key in ("deposits", "withdrawals")):
            raise PilotError("SUBING_SIMNOW_EXTERNAL_FUNDS_CHANGED")
        allowed_fills = self.known_fills
        if self.claim:
            allowed_fills = allowed_fills | {
                row["id"]
                for row in sample["fills"]
                if row["order_id"] == self.claim["native_id"]
            }
        if any(row["id"] not in allowed_fills for row in sample["fills"]):
            raise PilotError("SUBING_SIMNOW_FOREIGN_FILL")
        side = self.model.side if self.model else None
        if self.claim:
            outcome = reconcile(sample, self.claim, self.rejected)
            expected = (
                (self.claim["side"] if self.claim["kind"] == "OPEN" else None)
                if outcome
                else side
            )
            if outcome is None or not self.position_matches(sample, expected):
                return False
            self.resolve(datetime.fromisoformat(sample["observed_at"]), outcome or None)
        elif not self.position_matches(sample, side):
            raise PilotError("SUBING_SIMNOW_POSITION_MISMATCH")
        return True

    def resolve(self, known_at, fill=None, *, unsent=None):
        pending = self.model.pending
        at = known_at
        if self.claim:
            at = datetime.fromisoformat(self.claim["claimed_at"])
            if fill:
                at = max(at, datetime.fromisoformat(fill["occurred_at"]))
        at = max(at, self.model.last_at + timedelta(microseconds=1))
        if fill and pending["kind"] == "OPEN":
            facts = decode_execution(self.latest["execution"]).facts
            risk = planned_loss(
                D(fill["price"]), pending["initial_stop"], pending["side"], facts, 1
            )
            if risk is None or risk > D(POLICY["trade_loss_budget"]):
                reason = "SUBING_SIMNOW_NATIVE_FILL_REQUIRES_PROTECTION"
                self.record(
                    "halt",
                    {"reason": reason, "fill": fill, "known_at": known_at.isoformat()},
                    key=f"halt:{pending['decision_id']}",
                )
                raise PilotError(reason)
        ack = dict(
            event_id=f"ctp:ack:{pending['decision_id']}",
            kind="ack",
            at=at.isoformat(),
            contract=self.identity["contract"],
            decision_id=pending["decision_id"],
            status="FILLED" if fill else "CANCELLED",
            price=fill["price"] if fill else None,
            layer_ids=pending["layer_ids"] if fill else [],
        )
        self.record(
            "resolution",
            {
                "ack": ack,
                "fill": fill,
                "known_at": known_at.isoformat(),
                "unsent": unsent,
            },
            key=f"resolution:{pending['decision_id']}",
        )

    def observe(self, body, sample, now):
        execution = decode_execution(body["execution"])
        bar = execution.bar
        if self.model and self.model.last_at >= bar.bar_end:
            return
        funds = sample["account"]
        side = self.model.side if self.model else None
        side = side or candidate_side(
            body["technical"]["m30"]
            or (self.model.latest_frame if self.model else None)
        )
        facts = execution.facts
        equity, available, margin = (
            D(funds[key]) for key in ("equity", "available", "margin")
        )
        loss = self.day_equity[str(bar.trading_day)] - equity
        entry = self.model.trade_entry if self.model else None
        remaining = D(0)
        if entry:
            fee_kind = (
                "close_today" if entry["trading_day"] == bar.trading_day else "close"
            )
            remaining = (
                direction_sign(side) * (bar.close - entry["price"]) * facts.multiplier
                - entry["open_fee"]
                - facts.fees.amount(fee_kind, bar.close, facts.multiplier)
            )
        reserve = required_margin(bar.close, facts, side) + facts.fees.amount(
            "open", bar.close, facts.multiplier
        )
        timely = (
            timedelta(0) <= now - bar.confirmed_at <= MAX_AGE
            and now - bar.bar_end <= MAX_AGE
        )
        day_loss = loss >= D(POLICY["daily_loss_budget"])
        event = dict(
            body["technical"],
            reconciled=True,
            remaining_net=str(remaining),
            base_net=str(remaining) if entry else None,
            layer_nets={},
            round_loss=bool(entry and remaining <= -D(POLICY["trade_loss_budget"])),
            day_loss=day_loss,
            admission=bool(
                timely
                and not entry
                and not day_loss
                and equity > 0
                and (self.knowledge_floor is None or bar.bar_end > self.knowledge_floor)
                and available >= reserve
                and margin + reserve <= equity * D(POLICY["margin_fraction"])
            ),
        )
        self.record(
            "observe",
            {**body, "technical": event, "known_at": now.isoformat()},
            key=event["event_id"],
        )

    def prepare(self, sample, now):
        pending = self.model.pending if self.model else None
        if not pending or self.claim:
            return None
        execution = decode_execution(self.latest["execution"])
        bar, facts = execution.bar, execution.facts
        starts = (
            datetime.fromisoformat(self.latest["known_at"]),
            datetime.fromisoformat(sample["observed_at"]),
        )
        if (
            now <= pending["at"]
            or now - bar.bar_end > MAX_AGE
            or now < bar.confirmed_at
            or any(not timedelta(0) <= now - at <= MAX_AGE for at in starts)
        ):
            return None
        side, kind = pending["side"], pending["kind"]
        if kind not in {"OPEN", "CLOSE"}:
            raise PilotError("SUBING_SIMNOW_ONE_LOT_ONLY")
        opening = kind == "OPEN"
        if not self.position_matches(sample, None if opening else side):
            raise PilotError("SUBING_SIMNOW_POSITION_MISMATCH")
        if opening and (
            pending["cancel_requested"]
            or now - pending["at"] > MAX_AGE
            or self.latest["technical"]["day_end_window"]
        ):
            self.resolve(now)
            return None
        if bar.volume <= 0:
            return None
        if not any(
            datetime.fromisoformat(start) <= now < datetime.fromisoformat(end)
            for start, end in self.latest["sessions"]
        ):
            return None
        price = bar.close + facts.tick_size * direction_sign(order_direction(pending))
        price = max(facts.limit_down, min(facts.limit_up, price))
        if opening:
            risk = planned_loss(price, pending["initial_stop"], side, facts, 1)
            fund = sample["account"]
            equity, free, margin = (
                D(fund[field]) for field in ("equity", "available", "margin")
            )
            reserve = required_margin(price, facts, side) + facts.fees.amount(
                "open", price, facts.multiplier
            )
            if (
                risk is None
                or risk > D(POLICY["trade_loss_budget"])
                or free < reserve
                or margin + reserve > equity * D(POLICY["margin_fraction"])
                or self.day_equity[str(bar.trading_day)] - equity + risk
                > D(POLICY["daily_loss_budget"])
            ):
                self.resolve(now)
                return None
        return dict(
            decision_id=pending["decision_id"],
            contract=self.identity["contract"],
            side=side,
            kind=kind,
            price=str(price),
            offset="OPEN" if opening else "CLOSE",
            claimed_at=now.isoformat(),
            bar_end=bar.bar_end.isoformat(),
        )

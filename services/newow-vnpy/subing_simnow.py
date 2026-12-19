"""Shared SuBing and Huo Tian Da You execution against SimNow cabinet facts."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal as D
import json
import os
import re
import sqlite3
import stat
from zoneinfo import ZoneInfo

from app.market_data.observation_stream import FORWARD_MAX_DELAY
from app.market_data.market_foundation_scope import LIVE_FINALIZATION_DELAY

from app.simulation_center.store import check_order_prefix
from app.subing_model.account import decode_execution
from guiyi_quant.htdy_execution import FORMULA_VERSION as HTDY_FORMULA
from guiyi_quant.subing_decision import (
    _digest,
    REGIME_PROFILE,
    REGIME_RESEARCH_VERSION,
    _wire,
    candidate_side,
    direction_sign,
)
from guiyi_quant.subing_one_lot import (
    LEGACY_EXPANDED_PORTFOLIO_PRODUCTS,
    build_engine,
    planned_loss,
    portfolio_policy,
)
from guiyi_quant.subing_one_lot.portfolio import required_margin

VERSION = "subing_htdy_jm_shared_simnow_fak_v1"
EXECUTION_PROFILE = "simnow_ctp_native_minimum_v2"
ROLL_POLICY = "simnow_flat_rank1_v1"
SUBING = "subing_portfolio_16"
HTDY = "htdy_60m"
EXCHANGE = "DCE"
PRODUCT = "jm"
# Select the model identity recorded by the independent JM-only pilot.
POLICY = portfolio_policy(LEGACY_EXPANDED_PORTFOLIO_PRODUCTS)
MAX_AGE = timedelta(seconds=25)
TERMINAL_CANCEL = {"4", "5"}
MARKET_DELAYS = {"SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION", "SUBING_SIMNOW_COMPLETED_GAP",
                 "SIMNOW_SHARED_RECOVERY_AFTER_ACTIVATION", "SIMNOW_SHARED_COMPLETED_PREFIX_PENDING"}


class PilotError(ValueError):
    pass


MORNING_POLICY = "simnow_jm_night_to_day_v1"
AUTO_MORNING = "simnow_jm_market_interruption_v1"


def morning_deadline(evidence):
    return datetime.fromisoformat(evidence["sessions"][evidence.get("day_index", 1)][0]) + timedelta(minutes=8)


def morning_open(day, sessions, first_open, expected_open, *, day_index=1):
    """Authoritative JM sessions can omit the night before a holiday reopening."""
    if day_index not in (0, 1) or len(sessions) <= day_index:
        raise PilotError("SIMNOW_MORNING_SESSION_INVALID")
    night, start = sessions[0], sessions[day_index]
    opened = datetime.fromisoformat(start[0])
    local = opened.astimezone(ZoneInfo("Asia/Shanghai"))
    if (night[0] != first_open or first_open != expected_open
            or local.date().isoformat() != str(day) or local.time().isoformat() != "09:00:00"
            or opened + timedelta(minutes=8) > datetime.fromisoformat(start[1])
            or day_index and not datetime.fromisoformat(night[0]) < datetime.fromisoformat(night[1])
            < opened - timedelta(minutes=15)):
        raise PilotError("SIMNOW_MORNING_SESSION_INVALID")
    return opened


def verify_morning(proof, newer, expected_open, preflight):
    evidence = proof["morning"]
    index = evidence["day_index"] if evidence["policy"] == AUTO_MORNING else 1
    opened = morning_open(proof["next_day"], evidence["sessions"], proof["first_open"], expected_open,
                          day_index=index)
    when = datetime.fromisoformat(proof["at"])
    if (evidence["policy"] not in {MORNING_POLICY, AUTO_MORNING} or len(newer) != (2 if preflight else 4)
            or not opened - timedelta(minutes=15) <= datetime.fromisoformat(newer[0]["started_at"])
            < datetime.fromisoformat(newer[1]["observed_at"]) < opened
            or evidence["preopen"] != [item["observed_at"] for item in newer[:2]]):
        raise PilotError("SIMNOW_MORNING_PAIR_INVALID")
    if preflight:
        if when >= opened or evidence["bars"]:
            raise PilotError("SIMNOW_MORNING_SESSION_INVALID")
        return
    left, right = evidence["bars"]
    first, second = [datetime.fromisoformat(row["end"]) for row in (left, right)]
    if (not opened < first < second <= datetime.fromisoformat(newer[2]["started_at"])
            <= when < opened + timedelta(minutes=8)
            or second - first != timedelta(minutes=1) or when - first > timedelta(minutes=2)
            or not left["id"] or not right["id"] or left["id"] == right["id"]
            or int(left["stream"].split("-")[0]) >= int(right["stream"].split("-")[0])
            or datetime.fromisoformat(left["confirmed"]) >= datetime.fromisoformat(right["received"])
            or evidence["digest"] != _digest({k: v for k, v in evidence.items() if k != "digest"})):
        raise PilotError("SIMNOW_MORNING_PREFIX_INVALID")
    for bar, end in ((left, first), (right, second)):
        expected = f"{proof['next_day']}:{proof['identity']['contract']}:1m:{bar['end']}"
        if (bar["eligible"] is not True or bar["id"] != expected
                or not re.fullmatch(r"[0-9a-f]{64}", bar["original"])
                or datetime.fromisoformat(bar["confirmed"]) < end + LIVE_FINALIZATION_DELAY
                or not end <= datetime.fromisoformat(bar["received"])
                <= datetime.fromisoformat(bar["confirmed"]) <= end + FORWARD_MAX_DELAY
                or datetime.fromisoformat(bar["confirmed"]) > datetime.fromisoformat(newer[2]["started_at"])):
            raise PilotError("SIMNOW_MORNING_PREFIX_INVALID")


@dataclass(frozen=True)
class InstrumentVolume:
    minimum: int
    maximum: int

    def __post_init__(self):
        if (
            type(self.minimum) is not int
            or type(self.maximum) is not int
            or not 0 < self.minimum <= self.maximum <= 2**31 - 1
        ):
            raise PilotError("SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN")

    def quantity(self, kind, holding):
        if kind == "OPEN" and holding == 0:
            return self.minimum
        if kind == "CLOSE" and self.minimum <= holding <= self.maximum:
            return holding
        raise PilotError("SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN")


class Ledger:
    """Private single-owner journal. Persist the claim before any cabinet I/O."""

    def __init__(self, path, *, account_key=None):
        fd = os.open(path, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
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
        self.db.execute("""CREATE TABLE IF NOT EXISTS cabinet_samples (
            sequence INTEGER PRIMARY KEY, observed_at TEXT NOT NULL UNIQUE, payload TEXT NOT NULL
        )""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS account_binding (
            slot INTEGER PRIMARY KEY CHECK(slot=1), account_key TEXT NOT NULL
        )""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS pilot_checkpoint (
            slot INTEGER PRIMARY KEY CHECK(slot=1), payload TEXT NOT NULL
        )""")
        if account_key is not None:
            try:
                self.bind_account(account_key)
            except Exception:
                self.db.close()
                raise

    def bind_account(self, account_key):
        if not isinstance(account_key, str) or not re.fullmatch(
            r"[0-9a-f]{64}", account_key
        ):
            raise PilotError("SIMNOW_SHARED_CABINET_IDENTITY_INVALID")
        with self.db:
            stored = self.db.execute(
                "SELECT account_key FROM account_binding WHERE slot=1"
            ).fetchone()
            if stored is not None:
                if stored != (account_key,):
                    raise PilotError("SIMNOW_SHARED_CABINET_IDENTITY_CHANGED")
            elif self.db.execute(
                "SELECT EXISTS(SELECT 1 FROM events) OR EXISTS(SELECT 1 FROM cabinet_samples)"
            ).fetchone() == (1,):
                raise PilotError("SIMNOW_SHARED_CABINET_IDENTITY_UNPROVEN")
            else:
                self.db.execute(
                    "INSERT INTO account_binding(slot, account_key) VALUES (1, ?)",
                    (account_key,),
                )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def events(self):
        for kind, payload in self.db.execute(
            "SELECT kind, payload FROM events ORDER BY sequence"
        ):
            yield kind, json.loads(payload)

    def samples(self):
        for (payload,) in self.db.execute(
            "SELECT payload FROM cabinet_samples ORDER BY sequence"
        ):
            yield json.loads(payload)

    def publish(self, *samples):
        with self.db:
            previous = self.db.execute(
                "SELECT payload FROM cabinet_samples ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            previous = json.loads(previous[0]) if previous else None
            for sample in samples:
                if previous is not None:
                    check_order_prefix(previous, sample)
                    if previous["trading_day"] == sample["trading_day"]:
                        current_fills = {fill["id"]: fill for fill in sample["fills"]}
                        if any(
                            current_fills.get(fill["id"]) != fill
                            for fill in previous["fills"]
                        ):
                            raise PilotError("SIMNOW_SHARED_RETAINED_FILL_CONFLICT")
                self.db.execute(
                    "INSERT INTO cabinet_samples(observed_at, payload) VALUES (?, ?)",
                    (sample["observed_at"], json.dumps(_wire(sample), sort_keys=True)),
                )
                previous = sample

    def append(self, kind, payload, *, key=None):
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO events(kind, payload, identity) VALUES (?, ?, ?)",
                    (kind, json.dumps(_wire(payload), sort_keys=True), key),
                )
        except sqlite3.IntegrityError:
            raise PilotError("SUBING_SIMNOW_DUPLICATE_CLAIM") from None


def verify_flat_account(sample, day, balance):
    funds = sample["account"]
    if (
        sample["trading_day"] != str(day)
        or not balance.is_finite()
        or balance <= 0
        or any(D(funds[key]) != balance for key in ("equity", "available"))
        or any(D(funds[key]) != 0 for key in ("margin", "frozen_margin", "frozen_fee"))
        or any(row["quantity"] or row["frozen"] for row in sample["positions"])
    ):
        raise PilotError("SUBING_SIMNOW_BASELINE_UNPROVEN")


def verify_baseline(sample, day, balance):
    verify_flat_account(sample, day, balance)
    if sample["orders"] or sample["fills"]:
        raise PilotError("SUBING_SIMNOW_BASELINE_UNPROVEN")


def order_direction(action):
    return (
        action["side"]
        if action["kind"] == "OPEN"
        else ("SHORT" if action["side"] == "LONG" else "LONG")
    )


def reconcile(sample, action, rejected):
    """Return a fully matched native execution, a terminal no-fill, or unresolved."""
    quantity = action.get("quantity", 1)
    order = next(
        (row for row in sample["orders"] if row["id"] == action["native_id"]), None
    )
    fills = [
        fill for fill in sample["fills"] if fill["order_id"] == action["native_id"]
    ]
    if order is None:
        if fills and action["native_id"] in rejected:
            raise PilotError("SUBING_SIMNOW_FILL_CONFLICT")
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
        quantity,
    ) or D(order["price"]) != D(action["price"]):
        raise PilotError("SUBING_SIMNOW_ORDER_CONFLICT")
    bound = D(action["price"])
    claim_floor = datetime.fromisoformat(action["claimed_at"]).replace(microsecond=0)
    for fill in fills:
        price = D(fill["price"])
        if (
            (fill["exchange"], fill["contract"], fill["direction"], fill["offset"])
            != (EXCHANGE, action["contract"], order_direction(action), action["offset"])
            or type(fill["quantity"]) is not int
            or fill["quantity"] <= 0
            or not price.is_finite()
            or price <= 0
            or (price > bound if order["direction"] == "LONG" else price < bound)
            or not claim_floor
            <= datetime.fromisoformat(fill["occurred_at"])
            <= datetime.fromisoformat(sample["observed_at"])
        ):
            raise PilotError("SUBING_SIMNOW_FILL_CONFLICT")
    filled = sum(row["quantity"] for row in fills)
    if len({row["id"] for row in fills}) != len(fills) or filled > quantity:
        raise PilotError("SUBING_SIMNOW_FILL_CONFLICT")
    if order["status"] in TERMINAL_CANCEL | {"2"}:
        if not order["filled"] and not filled and order["status"] in TERMINAL_CANCEL:
            return False
        raise PilotError("SIMNOW_NATIVE_ATOMIC_SIZE_UNPROVEN")
    if order["status"] != "0" or not order["system_id"]:
        return None
    if order["filled"] != quantity:
        raise PilotError("SIMNOW_NATIVE_ATOMIC_SIZE_UNPROVEN")
    if filled < quantity:
        return None
    if len(fills) == 1:
        return fills[0]
    return {
        "quantity": quantity,
        "price": str(
            sum(D(row["price"]) * row["quantity"] for row in fills) / quantity
        ),
        "occurred_at": max(row["occurred_at"] for row in fills),
        "native_fills": sorted(fills, key=lambda row: row["id"]),
    }


class Pilot:
    def __init__(
        self, ledger, identity, *, adopt_empty_from=None, resume_flat_from=None
    ):
        self.ledger = ledger
        self.identity = identity
        self.target_identity = identity
        self.resume_flat_from = resume_flat_from
        self.query_recheck = False
        self.morning_pending = None
        self.statement_day = self.market_pause = None
        self.baseline = self.model = self.claim = self.latest = self.finished_day = (
            self.halt
        ) = None
        self.execution_started = False
        self.position_quantity = 0
        self.opening_order = None
        self.pending_signal = None
        self.last_rejection = None
        self.volume = None
        self.volume_day = None
        self.activation_after = None
        self.day_equity = {}
        self.bars, self.schedule, self.structures = {}, {}, {}
        self.known_orders, self.known_fills, self.rejected = set(), set(), {}
        self.settlement_attempts, self.unsent_orders = set(), set()
        self.knowledge_floor = None
        self.position_owner = self.htdy_side = self.htdy_target = self.htdy_signal = (
            None
        )
        self.htdy_attempt_bar = self.htdy_exit_signal = None
        self.halted_days = set()
        self.recovery = {}
        self.evaluations = {}
        self.deferred = {}
        self.audit_through = None
        self.resume_after = None
        self.decision_run_id = None
        self.carried_risk = {}
        for kind, payload in ledger.events():
            if kind == "baseline" and self.baseline is None:
                self.identity = payload["identity"]
            self._apply(kind, payload)
        # A new rank-1 is only a candidate. Replay and code handoff still
        # validate against the contract actually owned by the last segment.
        prior_contract = dict(identity, contract=self.identity["contract"]) if self.baseline else identity
        if resume_flat_from is not None:
            if self.identity.get(
                "code"
            ) != resume_flat_from or not self.can_resume_flat(prior_contract):
                raise PilotError("SIMNOW_SHARED_FLAT_RESUME_UNPROVEN")
        elif self.identity != prior_contract and (
            self.identity["code"] != adopt_empty_from or not self.can_adopt(identity)
        ):
            raise PilotError("SUBING_SIMNOW_RUN_IDENTITY_CHANGED")
        if self.rolling and adopt_empty_from is not None:
            raise PilotError("SUBING_SIMNOW_RUN_IDENTITY_CHANGED")

    @property
    def rolling(self):
        return self.identity["contract"] != self.target_identity["contract"]

    def closed_flat(self, previous):
        return (
            self.baseline is not None and self.identity.get("execution_profile") == EXECUTION_PROFILE
            and previous == self.finished_day == max(self.day_equity)
            and not self.halt and not self.recovery.get("hold") and not self.deferred
            and self.claim is None and self.opening_order is None and self.position_owner is None
            and self.position_quantity == 0 and self.position_side is None
            and self.htdy_side is None and self.htdy_exit_signal is None
            and not (self.model and self.model.pending and self.model.pending["kind"] != "OPEN")
        )

    def can_roll(self, contract, previous):
        return (self.closed_flat(previous) and contract != self.identity["contract"]
                and all(re.fullmatch(PRODUCT.upper() + r"[0-9]{4}", name)
                        for name in (self.identity["contract"], contract)))

    def needs_flat_day(self, market):
        return self.rolling or self.query_recheck or (
            getattr(market, "delayed_through", None) is not None
            and str(market.day) not in self.day_equity and self.closed_flat(market.context["previous"])
        )

    def flat_day_proof(self, market, first, second):
        """Validate all persisted rounds since the last reconciled day close."""
        if (market.contract != self.target_identity["contract"]
                or str(market.day) != second["trading_day"]
                or not self.rolling and not self.query_recheck and market.delayed_through is None):
            raise PilotError("SIMNOW_SHARED_CONTRACT_CHANGED")
        row = self.ledger.db.execute("SELECT payload FROM pilot_checkpoint WHERE slot=1").fetchone()
        if not row:
            raise PilotError("SIMNOW_ROLL_CHECKPOINT_MISSING")
        proof = dict(policy=ROLL_POLICY, previous=market.context["previous"], day=str(market.day),
                     previous_identity=self.identity, identity=self.target_identity,
                     metadata_hash=market.context["metadata_hash"], checkpoint=json.loads(row[0]),
                     first=first["observed_at"], second=second["observed_at"])
        self._verify_flat_day(proof)
        return proof

    def _verify_flat_day(self, proof):
        previous, target = proof["previous"], proof["identity"]
        checkpoint = proof["checkpoint"]
        if (proof["policy"] != ROLL_POLICY or proof["previous_identity"] != self.identity
                or not re.fullmatch(r"[0-9a-f]{64}", proof["metadata_hash"])
                or not self.closed_flat(previous)
                or not self.can_rebind(target)
                or checkpoint["contract"] != self.identity["contract"]
                or checkpoint["run_id"] != self.identity["run_id"]
                or checkpoint["quantity"] != 0
                or any(checkpoint[k] is not None for k in ("side", "owner", "opening_order"))):
            raise PilotError("SIMNOW_ROLL_LEDGER_CONFLICT")
        rows = [json.loads(raw) for raw, in self.ledger.db.execute(
            """SELECT payload FROM cabinet_samples WHERE sequence BETWEEN
               (SELECT sequence FROM cabinet_samples WHERE observed_at=?) AND
               (SELECT sequence FROM cabinet_samples WHERE observed_at=?) ORDER BY sequence""",
            (checkpoint["observed_at"], proof["second"]),
        )]
        if len(rows) < 3:
            raise PilotError("SIMNOW_ROLL_PAIR_UNPROVEN")
        close, first, second = rows[0], rows[-2], rows[-1]
        day = proof["day"]
        if self.morning_pending:
            evidence = self.morning_pending
            if (target != self.identity or evidence["metadata_hash"] != proof["metadata_hash"]
                    or datetime.fromisoformat(first["started_at"]) <= self.resume_after
                    or datetime.fromisoformat(second["observed_at"]) >=
                    morning_deadline(evidence)):
                raise PilotError("SIMNOW_MORNING_HANDOFF_INVALID")
        if (close["trading_day"] != previous or day <= previous
                or self.statement_day and day != self.statement_day
                or close["observed_at"] != checkpoint["observed_at"]
                or first["observed_at"] != proof["first"] or second["observed_at"] != proof["second"]
                or first["generation"] != second["generation"]
                or first["watermark"] != second["watermark"]
                or first["account"] != second["account"] or first["positions"] != second["positions"]
                or not self.cabinet(close)):
            raise PilotError("SIMNOW_ROLL_PAIR_UNPROVEN")
        equity = D(close["account"]["equity"])
        verify_flat_account(close, previous, equity)
        for prior, sample in zip(rows[:-1], rows[1:], strict=True):
            check_order_prefix(prior, sample)
            verify_baseline(sample, day, equity)
            funds = sample["account"]
            if (funds["currency"] != close["account"]["currency"]
                    or D(funds["previous_balance"]) != equity
                    or D(funds["deposits"]) or D(funds["withdrawals"])):
                raise PilotError("SIMNOW_ROLL_FUNDS_CONFLICT")
        return equity

    def resume_flat_day(self, proof):
        kind = "contract_roll" if self.rolling else (
            "query_warmup" if self.query_recheck else "delayed_warmup"
        )
        self.record(kind, proof, key=f"flat-day:{proof['day']}")
        self.resume_flat_from = None

    def _apply_flat_day(self, proof):
        equity = self._verify_flat_day(proof)
        if self.morning_pending and self.morning_pending["policy"] == AUTO_MORNING:
            self.market_pause = None
        self.query_recheck = False
        self.statement_day = self.morning_pending = None
        self.identity = proof["identity"]
        # The strategy's sequence starts at one for each rebuilt model.
        # Keep the account run stable but never reuse an old decision ID.
        self.decision_run_id = f"{self.identity['run_id']}:{self.identity['contract']}:{proof['day']}"
        self.activation_after = datetime.fromisoformat(proof["second"])
        self.day_equity[proof["day"]] = equity
        self.audit_through = None
        self.resume_after = self.activation_after
        self._reset_flat_strategy(carry_risk=True)

    def can_rebind(self, target):
        proposed = dict(target, contract=self.identity["contract"])
        return proposed == self.identity or self.can_resume_flat(proposed)

    def _reset_flat_strategy(self, *, carry_risk):
        # These values are derived from the replayed fills, independent of
        # contract-specific indicators. Retain them even across empty days.
        if carry_risk and self.model is not None:
            self.carried_risk = {
                key: getattr(self.model, key)
                for key in ("loss_streak", "loss_pause_day", "loss_pause_at",
                            "last_closed_net", "closed_trade_count")
            }
        self.model = self.latest = self.knowledge_floor = None
        self.evaluations.clear()
        self.deferred.clear()
        self.last_rejection = self.pending_signal = None
        self.htdy_side = self.htdy_target = self.htdy_signal = None
        self.htdy_attempt_bar = self.htdy_exit_signal = None
        self.bars, self.schedule, self.structures = {}, {}, {}
        self.volume = self.volume_day = None

    def resume_query_close(self, acknowledgement, identity, now):
        """One explicit post-close handoff. Never waive the empty-history startup gate."""
        row = self.ledger.db.execute("SELECT payload FROM pilot_checkpoint WHERE slot=1").fetchone()
        tail = self.ledger.db.execute(
            "SELECT observed_at FROM cabinet_samples ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        if not row or not tail or json.loads(row[0])["observed_at"] != tail[0]:
            raise PilotError("SIMNOW_QUERY_CLOSE_UNPROVEN")
        self.record("query_resume", dict(
            hold=acknowledgement, identity=identity, previous_code=self.identity["code"],
            checkpoint=json.loads(row[0]), at=now.isoformat(),
        ), key=f"query-resume:{acknowledgement}")

    def seal_delayed_session(self, acknowledgement, target, market, now):
        """Seal a flat interruption without synthesizing the missing strategy minutes."""
        old = self.ledger.db.execute("SELECT payload FROM pilot_checkpoint WHERE slot=1").fetchone()
        tail = self.ledger.db.execute(
            "SELECT payload FROM cabinet_samples ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        if not old or not tail or not self.latest or not self.baseline:
            raise PilotError("SIMNOW_DELAYED_CLOSE_UNPROVEN")
        sample = json.loads(tail[0])
        if (market.contract != self.identity["contract"] or str(market.day) != max(self.day_equity)
                or market.context["sessions"] != self.latest["sessions"]
                or not timedelta(0) <= now - datetime.fromisoformat(sample["observed_at"]) <= MAX_AGE):
            raise PilotError("SIMNOW_DELAYED_CLOSE_UNPROVEN")
        proof = dict(hold=acknowledgement, identity=target, previous_code=self.identity["code"],
                     previous_checkpoint=json.loads(old[0]), checkpoint=self.checkpoint_state(sample),
                     observed_through=self.latest["technical"]["at"], session_end=market.context["day_end"],
                     metadata_hash=market.context["metadata_hash"], at=now.isoformat())

        self._commit_close(proof, old, target, acknowledgement, statement=False)

    def _commit_close(self, proof, old, target, acknowledgement, *, statement):
        day, resume_after, recovery = self._validate_close(proof, interrupted=True, statement=statement)
        kind = "statement_close" if statement else "delayed_close"
        # The unique close and its projection must agree even after a process crash.
        with self.ledger.db:
            changed = self.ledger.db.execute(
                "UPDATE pilot_checkpoint SET payload=? WHERE slot=1 AND payload=?",
                (json.dumps(proof["checkpoint"], sort_keys=True), old[0]),
            )
            if changed.rowcount != 1:
                raise PilotError("SIMNOW_DELAYED_CLOSE_UNPROVEN")
            self.ledger.db.execute(
                "INSERT INTO events(kind,payload,identity) VALUES(?,?,?)",
                (kind, json.dumps(_wire(proof), sort_keys=True), f"delayed-close:{acknowledgement}"),
            )
        self._accept_close(day, target, resume_after, recovery)
        self.statement_day = proof.get("next_day")
        self.morning_pending = proof.get("morning")
        if self.morning_pending:
            self.target_identity = target

    def reconcile_statement(self, acknowledgement, target, market, statement, now, *, morning=None, preflight=False):
        """A previous-day statement and a NEW-day pair are separate evidence."""
        day = max(self.day_equity)
        old = self.ledger.db.execute("SELECT payload FROM pilot_checkpoint WHERE slot=1").fetchone()
        last_old = self.ledger.db.execute(
            """SELECT payload FROM cabinet_samples WHERE json_extract(payload,'$.trading_day')=?
               ORDER BY sequence DESC LIMIT 1""", (day,)
        ).fetchone()
        tail = self.ledger.db.execute(
            "SELECT payload FROM cabinet_samples ORDER BY sequence DESC LIMIT 2"
        ).fetchall()
        if (not old or not last_old or len(tail) != 2 or day != market.context["previous"]
                or market.contract != self.identity["contract"]):
            raise PilotError("SIMNOW_STATEMENT_CLOSE_UNPROVEN")
        second, first = (json.loads(row[0]) for row in tail)
        previous = json.loads(last_old[0])
        proof = dict(hold=acknowledgement, identity=target, previous_code=self.identity["code"],
                     previous_checkpoint=json.loads(old[0]), checkpoint=self.checkpoint_state(previous),
                     observed_through=self.latest["technical"]["at"], session_end=self.latest["sessions"][-1][1],
                     metadata_hash=market.context["metadata_hash"], at=now.isoformat(),
                     next_day=str(market.day), first_open=market.context["first_open"],
                     first=first["observed_at"], second=second["observed_at"], statement=statement)
        if morning is not None:
            proof["morning"] = morning
        if preflight:
            self._validate_close(proof, interrupted=True, statement=True, preflight=True)
            return
        self._commit_close(proof, old, target, acknowledgement, statement=True)

    def auto_morning_eligible(self, held=None):
        """Only a service-recorded technical interruption of this flat, inactive day."""
        held = self.recovery if held is None else held
        failure = held.get("failure") or {}
        if (held.get("morning_policy") != AUTO_MORNING or not held.get("hold")
                or held.get("phase") != "MANUAL_REQUIRED" or failure.get("reason") not in MARKET_DELAYS
                or failure.get("recovered_at") or failure.get("generation") != held.get("generation")
                or not self.baseline or not self.latest or not self.day_equity
                or self.query_recheck or self.morning_pending
                or self.halt or self.claim or self.deferred or self.position_side or self.position_quantity
                or self.position_owner or self.opening_order or self.htdy_side or self.htdy_exit_signal
                or self.audit_through or (self.htdy_target and not self.htdy_signal)
                or self.model and (self.model.pending or self.model.loss_pause_day)
                or self.carried_risk.get("loss_pause_day") and not self.model):
            return False
        day = max(self.day_equity)
        # Signal attribution outlives the corresponding order. Never carry an
        # actionable signal, but an earlier day's attribution is not an obligation.
        start = datetime.fromisoformat(self.latest["schedule"]["first_open"])
        if (self.pending_signal and datetime.fromisoformat(self.pending_signal["processed_at"]) >= start
                or self.htdy_signal and datetime.fromisoformat(self.htdy_signal["observed_at"]) >= start
                and self.htdy_attempt_bar != self.htdy_signal["bar_end"]):
            return False
        # Native fill IDs include the trading day. An earlier, already reconciled
        # flat day must not disable this policy for the lifetime of the account.
        return (day not in self.halted_days and self.finished_day != day
                and failure.get("trading_day") == day.replace("-", "")
                and self.latest["technical"]["trading_day"] == day
                and (not self.market_pause or self.market_pause["day"] == day
                     and self.market_pause["reason"] in MARKET_DELAYS)
                and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}:.+", key)
                        and key[:10] in self.day_equity and key[:10] < day for key in self.known_fills))

    def _validate_close(self, proof, *, interrupted=False, statement=False, preflight=False):
        held = self.recovery
        target, checkpoint = proof["identity"], proof["checkpoint"]
        failure = held.get("failure") or {}
        automatic = statement and proof.get("morning", {}).get("policy") == AUTO_MORNING
        if automatic and (not self.auto_morning_eligible() or target != self.identity):
            raise PilotError("SIMNOW_MORNING_INELIGIBLE")
        if (not self.baseline or not proof["hold"] or held.get("hold") != proof["hold"]
                or held["phase"] != "MANUAL_REQUIRED"
                or not automatic and failure.get("reason") != ("SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION" if interrupted
                                             else "SUBING_SIMNOW_NATIVE_QUERY_TIMEOUT")
                or (not interrupted and failure.get("section") != "account") or failure.get("recovered_at")
                or proof["previous_code"] != self.identity["code"]
                or not re.fullmatch(r"[0-9a-f]{64}", target["code"])
                or dict(self.identity, code=target["code"]) != target
                or target.get("execution_profile") != EXECUTION_PROFILE
                or self.halt or self.deferred or self.claim or (self.known_fills and not automatic)
                or self.opening_order or self.position_side or self.position_quantity
                or self.position_owner or self.htdy_side or self.htdy_exit_signal
                or (self.model and self.model.pending) or not self.latest
                or checkpoint["contract"] != target["contract"]
                or checkpoint["run_id"] != target["run_id"] or checkpoint["quantity"] != 0
                or any(checkpoint[k] is not None for k in ("side", "owner", "opening_order"))):
            raise PilotError("SIMNOW_QUERY_CLOSE_UNPROVEN")
        end = datetime.fromisoformat(self.latest["sessions"][-1][1])
        # The final endpoint can only be confirmed after the close.
        hold_limit = end + timedelta(minutes=5) if automatic else end
        day = max(self.day_equity)
        technical = self.latest["technical"]
        rows = self.ledger.db.execute(
            """SELECT payload FROM cabinet_samples WHERE sequence <=
               (SELECT sequence FROM cabinet_samples WHERE observed_at=?)
               ORDER BY sequence DESC LIMIT 2""", (checkpoint["observed_at"],)
        ).fetchall()
        if (len(rows) != 2 or self.finished_day == day or technical["trading_day"] != day
                or failure.get("trading_day") != day.replace("-", "")):
            raise PilotError("SIMNOW_QUERY_CLOSE_UNPROVEN")
        second, first = (json.loads(row[0]) for row in rows)
        if interrupted:
            old = proof["previous_checkpoint"]
            if (proof["observed_through"] != technical["at"]
                    or datetime.fromisoformat(proof["session_end"]) != end
                    or not re.fullmatch(r"[0-9a-f]{64}", proof["metadata_hash"])
                    or not datetime.fromisoformat(technical["at"]) <= datetime.fromisoformat(failure["failed_at"])
                    <= datetime.fromisoformat(held["changed_at"]) <= hold_limit
                    or failure["generation"] != held["generation"]
                    or (not automatic and (self.pending_signal or self.htdy_target or self.htdy_signal))
                    or self.audit_through
                    or old["run_id"] != target["run_id"] or old["contract"] != target["contract"]
                    or old["quantity"] or any(old[k] is not None for k in ("side", "owner", "opening_order"))
                    or datetime.fromisoformat(old["observed_at"]) > datetime.fromisoformat(held["changed_at"])
                    or checkpoint != self.checkpoint_state(second)):
                raise PilotError("SIMNOW_DELAYED_CLOSE_UNPROVEN")
            interval = self.ledger.db.execute(
                """SELECT payload FROM cabinet_samples WHERE sequence BETWEEN
                   (SELECT sequence FROM cabinet_samples WHERE observed_at=?) AND
                   (SELECT sequence FROM cabinet_samples WHERE observed_at=?) ORDER BY sequence""",
                (old["observed_at"], second["observed_at"]),
            ).fetchall()
            if len(interval) < (1 if statement else 3):
                raise PilotError("SIMNOW_DELAYED_CLOSE_UNPROVEN")
            samples = [json.loads(row[0]) for row in interval]
            for a, b in zip(samples, samples[1:]):
                check_order_prefix(a, b)
        else:
            if datetime.fromisoformat(technical["at"]) != end or technical["reconciled"] or technical["admission"]:
                raise PilotError("SIMNOW_QUERY_CLOSE_UNPROVEN")
            samples = (first, second)
        if statement:
            from simnow_statement import verify_statement
            balance = self.day_equity[day]
            verify_statement(proof["statement"], day, target["account_key"], balance)
            # A crash can leave earlier complete pairs persisted under the same hold.
            # Recheck all of them; never skip an intervening discrepancy.
            newer = [json.loads(row[0]) for row in self.ledger.db.execute(
                """SELECT payload FROM cabinet_samples WHERE sequence >
                   (SELECT sequence FROM cabinet_samples WHERE observed_at=?) AND sequence <=
                   (SELECT sequence FROM cabinet_samples WHERE observed_at=?) ORDER BY sequence""",
                (checkpoint["observed_at"], proof["second"]),
            )]
            if not newer or len(newer) % 2 or proof["next_day"] <= day:
                raise PilotError("SIMNOW_STATEMENT_CLOSE_UNPROVEN")
            previous = samples[-1]
            for first, second in zip(newer[::2], newer[1::2], strict=True):
                if (first["generation"] <= previous["generation"]
                        or not end <= datetime.fromisoformat(first["started_at"])
                        <= datetime.fromisoformat(first["observed_at"])
                        < datetime.fromisoformat(second["started_at"]) <= datetime.fromisoformat(second["observed_at"])
                        or any(first[k] != second[k] for k in
                               ("generation", "watermark", "account", "positions", "orders", "fills"))):
                    raise PilotError("SIMNOW_STATEMENT_CLOSE_UNPROVEN")
                check_order_prefix(previous, first)
                check_order_prefix(first, second)
                previous = second
            when = datetime.fromisoformat(proof["at"])
            if "morning" in proof:
                if proof["morning"]["metadata_hash"] != proof["metadata_hash"]:
                    raise PilotError("SIMNOW_MORNING_SESSION_INVALID")
                verify_morning(proof, newer, self.latest["schedule"]["next_open"], preflight)
            elif when >= datetime.fromisoformat(proof["first_open"]):
                raise PilotError("SIMNOW_STATEMENT_CLOSE_UNPROVEN")
            if (first["observed_at"] != proof["first"] or second["observed_at"] != proof["second"]
                    or datetime.fromisoformat(samples[-1]["observed_at"]) > datetime.fromisoformat(held["changed_at"])
                    or when - datetime.fromisoformat(second["observed_at"]) > MAX_AGE):
                raise PilotError("SIMNOW_STATEMENT_CLOSE_UNPROVEN")
            for row in newer:
                verify_baseline(row, proof["next_day"], balance)
                funds = row["account"]
                if (funds["currency"] != samples[-1]["account"]["currency"] or funds["currency"] != "CNY"
                        or D(funds["previous_balance"]) != balance
                        or D(funds["deposits"]) or D(funds["withdrawals"])):
                    raise PilotError("SIMNOW_ROLL_FUNDS_CONFLICT")
        if (datetime.fromisoformat(held["changed_at"]) > hold_limit
                or not end <= datetime.fromisoformat(first["started_at"]) <= datetime.fromisoformat(first["observed_at"])
                < datetime.fromisoformat(second["started_at"]) <= datetime.fromisoformat(second["observed_at"])
                <= datetime.fromisoformat(proof["at"])
                or first["generation"] <= held["generation"]
                or any(first[k] != second[k] for k in
                       ("generation", "watermark", "account", "positions", "orders", "fills"))):
            raise PilotError("SIMNOW_QUERY_CLOSE_UNPROVEN")
        expected = {k for k in self.known_orders - self.unsent_orders if k.startswith(day + ":")}
        for sample in samples:
            verify_flat_account(sample, day, self.day_equity[day])
            funds = sample["account"]
            if (D(funds["previous_balance"]) != self.day_equity[day]
                    or D(funds["deposits"]) or D(funds["withdrawals"]) or sample["fills"]
                    or {row["id"] for row in sample["orders"]} != expected
                    or len(sample["orders"]) != len(expected)
                    or any(row["status"] not in TERMINAL_CANCEL or row["filled"]
                           or row["contract"] != target["contract"] for row in sample["orders"])
                    or not self.cabinet(sample)):
                raise PilotError("SIMNOW_QUERY_CLOSE_UNPROVEN")
        recovery = dict(phase="WAITING_SESSION", generation=second["generation"],
                        connections=0, queries=0, hold=None, changed_at=proof["at"],
                        failure=dict(failure, recovered_at=proof["at"]), resume_after=proof["at"])
        return day, datetime.fromisoformat(proof["at"]), recovery

    def _accept_close(self, day, target, resume_after, recovery):
        self.finished_day = day
        self.query_recheck = True
        self.identity = target
        self.resume_after = resume_after
        self.recovery = recovery

    def can_resume_flat(self, identity):
        return (
            self.baseline is not None
            and self.identity.get("execution_profile") == EXECUTION_PROFILE
            and {**self.identity, "code": identity["code"]} == identity
            and self.claim is None
            and not self.known_orders
            and not self.known_fills
            and self.position_owner is None
            and self.position_quantity == 0
            and self.halt is None
        )

    def can_adopt(self, identity):
        previous = self.identity
        return (
            self.baseline is not None
            and not self.execution_started
            and "execution_profile" not in previous
            and identity.get("execution_profile") == EXECUTION_PROFILE
            and previous["code"] != identity["code"]
            and previous.keys() | {"execution_profile"} == identity.keys()
            and all(previous[key] == identity[key] for key in previous if key != "code")
        )

    def pause_market(self, reason, day, now):
        if (reason not in MARKET_DELAYS or self.recovery.get("hold") or self.halt
                or self.claim or self.deferred or str(day) not in self.day_equity):
            raise PilotError(reason)
        if self.market_pause is None:
            anchor = self.ledger.db.execute("SELECT max(sequence) FROM cabinet_samples").fetchone()[0]
            self.record("market_pause", dict(day=str(day), reason=reason, at=now.isoformat(), anchor=anchor))

    def check_pause_sample(self, sample, *, replay=False):
        day, funds = sample["trading_day"], sample["account"]
        equity = D(funds["equity"])
        if (self.claim or not self.cabinet(sample) or funds["currency"] != "CNY"
                or D(funds["previous_balance"]) != self.day_equity[day]
                or any(D(funds[k]) for k in ("deposits", "withdrawals", "frozen_margin", "frozen_fee"))
                or not equity.is_finite() or equity <= 0 or not D(funds["available"]).is_finite()
                or D(funds["available"]) < 0 or not D(funds["margin"]).is_finite()
                or D(funds["margin"]) < 0 or not self.position_quantity and D(funds["margin"])):
            raise PilotError("SIMNOW_MARKET_ACCOUNT_CONFLICT")
        if not self.position_quantity:
            verify_flat_account(sample, day, equity if sample["fills"] else self.day_equity[day])
        if self.day_equity[day] - equity >= D(POLICY["daily_loss_budget"]) and day not in self.halted_days:
            if replay:
                raise PilotError("SIMNOW_MARKET_RISK_CONFLICT")
            self.record("daily_loss", dict(day=day, equity=str(equity), observed_at=sample["observed_at"]),
                        key=f"daily-loss:{day}")

    def resume_market(self, bars, first, second, now):
        proof = dict(paused=self.market_pause, bars=[at.isoformat() for at in bars],
                     first=first["observed_at"], second=second["observed_at"], at=now.isoformat())
        self._verify_market_resume(proof)
        self.ledger.append("market_resume", proof, key=f"market-resume:{proof['second']}")
        self._accept_market_resume(proof)

    def _verify_market_resume(self, proof):
        if (not self.market_pause or self.market_pause != proof["paused"]
                or self.recovery.get("hold") or self.halt or self.claim or self.deferred
                or self.query_recheck or self.market_pause["reason"] not in MARKET_DELAYS
                or not self.position_owner and (self.opening_order or self.position_quantity or self.position_side
                    or self.htdy_exit_signal or self.model and self.model.pending and self.model.pending["kind"] != "OPEN")):
            raise PilotError("SIMNOW_MARKET_RESUME_CONFLICT")
        rows = self.ledger.db.execute(
            """SELECT payload FROM cabinet_samples WHERE sequence <=
               (SELECT sequence FROM cabinet_samples WHERE observed_at=?)
               ORDER BY sequence DESC LIMIT 2""", (proof["second"],)
        ).fetchall()
        if len(rows) != 2:
            raise PilotError("SIMNOW_MARKET_PAIR_UNPROVEN")
        second, first = (json.loads(row[0]) for row in rows)
        a, b = map(datetime.fromisoformat, proof["bars"])
        observed, now = map(datetime.fromisoformat, (proof["second"], proof["at"]))
        day = second["trading_day"]
        if (day != max(self.day_equity) or day < self.market_pause["day"]
                or first["trading_day"] != day or first["observed_at"] != proof["first"]
                or second["observed_at"] != proof["second"]
                or first["generation"] != self.recovery["generation"]
                or any(first[k] != second[k] for k in
                       ("generation", "watermark", "account", "positions", "orders", "fills"))
                or b - a != timedelta(minutes=1) or now - b > timedelta(minutes=2)
                or not datetime.fromisoformat(self.market_pause["at"]) < a < b
                <= datetime.fromisoformat(first["started_at"]) <= datetime.fromisoformat(proof["first"])
                < datetime.fromisoformat(second["started_at"]) <= observed <= now
                or now - observed > MAX_AGE):
            raise PilotError("SIMNOW_MARKET_PAIR_UNPROVEN")
        for raw, in self.ledger.db.execute(
            """SELECT payload FROM cabinet_samples WHERE sequence > ? AND sequence <=
               (SELECT sequence FROM cabinet_samples WHERE observed_at=?) ORDER BY sequence""",
            (self.market_pause["anchor"] or 0, proof["second"]),
        ):
            self.check_pause_sample(json.loads(raw), replay=True)

    def _accept_market_resume(self, proof):
        # Never clear an exit, an allocation, a loss limit or the original run.
        if self.position_owner is None:
            volume, day = self.volume, self.volume_day
            self._reset_flat_strategy(carry_risk=True)
            self.volume, self.volume_day = volume, day
            self.decision_run_id = f"{self.identity['run_id']}:market:{proof['second']}"
        self.market_pause = None
        self.activation_after = self.resume_after = datetime.fromisoformat(proof["at"])

    def _apply(self, kind, payload):
        if kind == "market_pause":
            if self.market_pause or payload["reason"] not in MARKET_DELAYS:
                raise PilotError("SIMNOW_MARKET_PAUSE_CONFLICT")
            self.market_pause = payload
            return
        if kind == "market_resume":
            self._verify_market_resume(payload)
            self._accept_market_resume(payload)
            return
        if kind in {"query_resume", "delayed_close", "statement_close"}:
            day, resume_after, recovery = self._validate_close(
                payload, interrupted=kind != "query_resume", statement=kind == "statement_close"
            )
            self._accept_close(day, payload["identity"], resume_after, recovery)
            self.statement_day = payload.get("next_day")
            self.morning_pending = payload.get("morning")
            return
        if kind == "connection":
            self.recovery = payload
            if payload.get("resume_after"):
                self.resume_after = datetime.fromisoformat(payload["resume_after"])
            return
        if kind == "handover_revision":
            if (not self.recovery.get("hold") or payload["hold"] != self.recovery["hold"]
                    or payload["previous_code"] != self.identity["code"]
                    or not self.can_resume_flat(self.identity)):
                raise PilotError("SIMNOW_HANDOVER_PROOF_CONFLICT")
            return
        if kind == "before_fill":
            saved = self.deferred.pop(payload["event_id"])
            self.audit_through = datetime.fromisoformat(saved["technical"]["at"])
            return
        if kind in {"deferred", "watch"}:
            if kind == "deferred":
                self.deferred[payload["technical"]["event_id"]] = payload
            self.evaluations[SUBING] = dict(at=payload["technical"]["at"],
                                           actions=["AWAITING_ACCOUNT"], reconciled=False)
            if signal := payload.get("htdy"):
                self.evaluations[HTDY] = dict(at=signal["bar_end"],
                                              actions=signal["directions"], reconciled=False)
            return
        if kind not in {"baseline", "settlement_claim", "execution_revision"}:
            self.execution_started = True
        if kind == "baseline":
            if self.baseline is not None or payload["identity"] != self.identity:
                raise PilotError("SUBING_SIMNOW_RUN_IDENTITY_CHANGED")
            effective = datetime.fromisoformat(self.identity["day"]).date()
            day = datetime.fromisoformat(payload["sample"]["trading_day"]).date()
            if day < effective:
                raise PilotError("SUBING_SIMNOW_EFFECTIVE_DAY_NOT_REACHED")
            verify_baseline(payload["sample"], day, D(self.identity["balance"]))
            self.baseline = payload["sample"]
            self.day_equity[str(day)] = D(self.baseline["account"]["equity"])
            self.activation_after = datetime.fromisoformat(self.baseline["observed_at"])
        elif kind == "execution_revision":
            sample = payload["sample"]
            day = sample["trading_day"]
            if (
                payload["previous_code"] != self.identity["code"]
                or not self.can_adopt(payload["identity"])
                or day < self.baseline["trading_day"]
            ):
                raise PilotError("SUBING_SIMNOW_RUN_IDENTITY_CHANGED")
            verify_baseline(sample, day, D(self.identity["balance"]))
            if day != self.baseline["trading_day"]:
                if any(
                    D(sample["account"][key]) for key in ("deposits", "withdrawals")
                ):
                    raise PilotError("SUBING_SIMNOW_EXTERNAL_FUNDS_CHANGED")
                self.day_equity[day] = D(sample["account"]["equity"])
            self.identity = payload["identity"]
            self.activation_after = datetime.fromisoformat(sample["observed_at"])
        elif kind == "flat_resume":
            sample = payload["sample"]
            day = sample["trading_day"]
            resumed_at = datetime.fromisoformat(sample["observed_at"])
            last_bar = (
                datetime.fromisoformat(self.latest["technical"]["at"])
                if self.latest
                else self.activation_after
            )
            if (
                payload["previous_code"] != self.identity["code"]
                or not self.can_resume_flat(payload["identity"])
                or day < max(self.day_equity)
                or day == self.finished_day
                or not max(self.activation_after, last_bar) < resumed_at
            ):
                raise PilotError("SIMNOW_SHARED_FLAT_RESUME_UNPROVEN")
            verify_baseline(sample, day, D(self.identity["balance"]))
            if any(D(sample["account"][key]) for key in ("deposits", "withdrawals")):
                raise PilotError("SUBING_SIMNOW_EXTERNAL_FUNDS_CHANGED")
            self.identity = payload["identity"]
            self.activation_after = resumed_at
            self.day_equity[day] = D(sample["account"]["equity"])
            # Old code handoffs retain their exact historical decision IDs.
            if payload.get("roll_policy") == ROLL_POLICY:
                self.decision_run_id = f"{self.identity['run_id']}:resume:{sample['observed_at']}"
            self._reset_flat_strategy(carry_risk=payload.get("roll_policy") == ROLL_POLICY)
        elif kind in {"contract_roll", "delayed_warmup", "query_warmup"}:
            if (kind == "contract_roll" and not self.can_roll(payload["identity"]["contract"], payload["previous"])
                    or kind == "query_warmup" and not self.query_recheck
                    or kind != "contract_roll" and payload["identity"]["contract"] != self.identity["contract"]):
                raise PilotError("SIMNOW_ROLL_LEDGER_CONFLICT")
            self._apply_flat_day(payload)
        elif kind == "instrument_volume":
            if payload["day"] not in self.day_equity:
                raise PilotError("SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN")
            self.volume_day = payload["day"]
            self.volume = InstrumentVolume(payload["minimum"], payload["maximum"])
        elif kind == "settlement_claim":
            self.settlement_attempts.add(payload["day"])
        elif kind == "settlement_confirmed":
            if (payload["day"] not in self.settlement_attempts
                    or payload["proof"]["status"] != "CONFIRMED"
                    or payload["proof"]["trading_day"] != payload["day"].replace("-", "")
                    or not payload["source_id"]):
                raise PilotError("SUBING_SIMNOW_SETTLEMENT_UNPROVEN")
        elif kind == "day_start":
            self.day_equity[payload["day"]] = D(payload["previous_balance"])
        elif kind == "day_end":
            self.finished_day = payload["day"]
        elif kind == "daily_loss":
            self.halted_days.add(payload["day"])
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
                    portfolio_products=LEGACY_EXPANDED_PORTFOLIO_PRODUCTS,
                )
                self.model = model(
                    bar.physical_contract,
                    self.decision_run_id or self.identity["run_id"],
                    regime_research_profile=REGIME_PROFILE,
                )
                for key, value in self.carried_risk.items():
                    setattr(self.model, key, value)
                if self.model.regime != "UNKNOWN":
                    self.model.regime_since = datetime.fromisoformat(
                        payload["schedule"]["first_open"]
                    )
            technical = payload["technical"]
            self.deferred.pop(technical["event_id"], None)
            result = self.model.apply(technical)
            self.evaluations[SUBING] = {
                "at": technical["at"],
                "actions": [action["kind"] for action in result["actions"]],
                "reconciled": technical["reconciled"],
            }
            if signal := payload.get("htdy"):
                self.evaluations[HTDY] = {
                    "at": signal["bar_end"], "actions": signal["directions"],
                    "reconciled": technical["reconciled"],
                }
            for action in result["actions"]:
                if action["kind"] in {"OPEN", "CLOSE"}:
                    self.pending_signal = {
                        "signal_id": payload["technical"]["event_id"],
                        "signal_known_at": payload.get("signal_known_at", bar.confirmed_at.isoformat()),
                        "processed_at": payload["known_at"],
                    }
                elif action["kind"] == "REJECT":
                    self.last_rejection = dict(
                        strategy=SUBING, reasons=action["reasons"],
                        observed_at=payload["known_at"],
                    )
            self.latest = payload
            self.update_htdy(payload.get("htdy"), bar.bar_end)
        elif kind == "denial":
            self.last_rejection = payload
        elif kind == "claim":
            strategy = payload.get("strategy", SUBING)
            holding = payload["kind"] == "CLOSE"
            if (
                self.claim is not None
                or payload["native_id"] in self.known_orders
                or strategy not in {SUBING, HTDY}
                or payload["kind"] not in {"OPEN", "CLOSE"}
                or payload["offset"] != payload["kind"]
                or payload["side"] not in {"LONG", "SHORT"}
                or payload["contract"] != self.identity["contract"]
                or (holding and payload["side"] != self.position_side)
                or (
                    self.position_owner != strategy
                    if holding
                    else self.position_owner is not None
                )
            ):
                raise PilotError("SIMNOW_SHARED_CLAIM_CONFLICT")
            if self.identity.get("execution_profile") == EXECUTION_PROFILE and (
                payload["native_id"].split(":", 1)[0] != self.volume_day
                or type(payload.get("quantity")) is not int
                or payload["quantity"] != self.order_quantity(payload["kind"])
            ):
                raise PilotError("SIMNOW_SHARED_CLAIM_CONFLICT")
            if strategy == SUBING and (
                self.model.pending is None
                or self.model.pending["decision_id"] != payload["decision_id"]
            ):
                raise PilotError("SUBING_SIMNOW_CLAIM_CONFLICT")
            if strategy == HTDY:
                self.htdy_attempt_bar = payload["bar_end"]
            self.claim = payload
            self.known_orders.add(payload["native_id"])
        elif kind == "reject":
            if self.claim is None or self.claim["native_id"] != payload["native_id"]:
                raise PilotError("SUBING_SIMNOW_REJECT_CONFLICT")
            self.rejected[payload["native_id"]] = payload
        elif kind == "halt":
            self.halt = payload["reason"]
        elif kind == "resolution":
            fill = payload["fill"]
            strategy = self.claim.get("strategy", SUBING) if self.claim else SUBING
            if strategy == HTDY:
                if fill:
                    self.htdy_side = (
                        self.claim["side"] if self.claim["kind"] == "OPEN" else None
                    )
                    self.htdy_exit_signal = None
            else:
                ack = payload["ack"]
                if fill:
                    self.bars[datetime.fromisoformat(ack["at"])] = decode_execution(
                        self.latest["execution"]
                    )
                self.model.apply(ack)
            if fill:
                if self.claim is None:
                    raise PilotError("SIMNOW_SHARED_FILL_WITHOUT_CLAIM")
                self.position_owner = strategy if self.claim["kind"] == "OPEN" else None
                self.position_quantity = fill["quantity"] if self.position_owner else 0
                self.opening_order = self.claim["native_id"] if self.position_owner else None
                self.known_fills.update(
                    row["id"] for row in fill.get("native_fills", [fill])
                )
            if self.claim:
                self.knowledge_floor = datetime.fromisoformat(payload["known_at"])
            if payload.get("unsent"):
                self.unsent_orders.add(self.claim["native_id"])
            self.claim = None
        else:
            raise PilotError("SUBING_SIMNOW_LEDGER_EVENT_INVALID")

    def update_htdy(self, signal, bar_end):
        if signal is None:
            return
        at = datetime.fromisoformat(signal["bar_end"])
        seen = datetime.fromisoformat(signal["observed_at"])
        directions = signal["directions"]
        if (
            at != bar_end
            or seen <= at
            or signal["contract"] != self.identity["contract"]
            or not re.fullmatch(r"[0-9a-f]{64}", signal["input_hash"])
            or (
                signal["previous_bar_end"] is not None
                and datetime.fromisoformat(signal["previous_bar_end"]) >= at
            )
            or len(set(directions)) != len(directions)
            or not set(directions) <= {"buy", "sell"}
        ):
            raise PilotError("HTDY_SIMNOW_SIGNAL_IDENTITY_INVALID")
        if not directions:
            return
        self.htdy_signal = signal
        if len(directions) != 1:
            self.htdy_target = self.htdy_side
        else:
            self.htdy_target = "LONG" if directions == ["buy"] else "SHORT"
            if self.position_owner == HTDY and self.htdy_target != self.htdy_side:
                self.htdy_exit_signal = self.htdy_exit_signal or signal

    @property
    def position_side(self):
        if self.position_owner == HTDY:
            return self.htdy_side
        return self.model.side if self.model else None

    def record(self, kind, payload, *, key=None):
        self._apply(kind, payload)
        self.ledger.append(kind, payload, key=key)

    def start(self, sample):
        if self.rolling:
            raise PilotError("SIMNOW_SHARED_CONTRACT_CHANGED")
        if self.halt:
            raise PilotError(self.halt)
        if self.resume_flat_from is not None:
            samples = list(self.ledger.samples())
            day = sample["trading_day"]
            if (
                len(samples) < 2
                or samples[-1] != sample
                or samples[-2]["trading_day"] != day
            ):
                raise PilotError("SIMNOW_SHARED_FLAT_RESUME_UNPROVEN")
            for prior in samples:
                verify_baseline(
                    prior, prior["trading_day"], D(self.identity["balance"])
                )
            self.record(
                "flat_resume",
                {
                    "previous_code": self.resume_flat_from,
                    "roll_policy": ROLL_POLICY,
                    "identity": self.target_identity,
                    "sample": sample,
                },
                key=f"flat-resume:{sample['observed_at']}",
            )
            self.resume_flat_from = None
            return
        if self.baseline is None:
            self.record(
                "baseline",
                {"identity": self.identity, "sample": sample},
                key="baseline",
            )
        elif self.identity != self.target_identity:
            samples = list(self.ledger.samples())
            day = sample["trading_day"]
            if (
                len(samples) < 2
                or samples[-1] != sample
                or samples[-2]["trading_day"] != day
                or day < self.baseline["trading_day"]
            ):
                raise PilotError("SIMNOW_SHARED_EMPTY_HANDOFF_UNPROVEN")
            for prior in samples:
                verify_baseline(
                    prior, prior["trading_day"], D(self.identity["balance"])
                )
            self.record(
                "execution_revision",
                {
                    "previous_code": self.identity["code"],
                    "identity": self.target_identity,
                    "sample": sample,
                },
                key="execution-revision",
            )

    def bind_volume(self, day, volume):
        if self.volume_day != str(day) or self.volume != volume:
            self.record(
                "instrument_volume",
                {"day": str(day), "minimum": volume.minimum, "maximum": volume.maximum},
            )

    def order_quantity(self, kind):
        if self.volume is None:
            raise PilotError("SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN")
        return self.volume.quantity(kind, self.position_quantity)

    def position_matches(self, sample, expected, quantity=None):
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
            and active[0]["quantity"]
            == (self.position_quantity if quantity is None else quantity)
            and active[0]["frozen"] == 0
        )

    def begin_market_day(self, market, sample):
        day = str(market.day)
        if self.query_recheck:
            raise PilotError("SIMNOW_QUERY_CLOSE_UNPROVEN")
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
        side = self.position_side
        if self.claim:
            outcome = reconcile(sample, self.claim, self.rejected)
            expected = (
                (self.claim["side"] if self.claim["kind"] == "OPEN" else None)
                if outcome
                else side
            )
            opening_quantity = (
                self.claim.get("quantity", 1) if outcome and expected else None
            )
            if outcome is None or not self.position_matches(
                sample, expected, opening_quantity
            ):
                return False
            observed_at = datetime.fromisoformat(sample["observed_at"])
            if outcome and self.claim.get("strategy") == HTDY:
                filled_at = datetime.fromisoformat(outcome["occurred_at"])
                for event_id, body in list(self.deferred.items()):
                    if datetime.fromisoformat(body["technical"]["at"]) <= filled_at:
                        self.record("before_fill", {"event_id": event_id}, key=f"before-fill:{event_id}")
            self.resolve(observed_at, outcome or None)
            self.drain_deferred(observed_at)
        elif not self.position_matches(sample, side):
            raise PilotError("SUBING_SIMNOW_POSITION_MISMATCH")
        return True

    def resolve(self, known_at, fill=None, *, unsent=None):
        if self.claim and self.claim.get("strategy") == HTDY:
            self.record(
                "resolution",
                {"fill": fill, "known_at": known_at.isoformat(), "unsent": unsent},
                key=f"resolution:{self.claim['decision_id']}",
            )
            return
        pending = self.model.pending
        at = known_at
        if self.claim:
            at = datetime.fromisoformat(self.claim["claimed_at"])
            if fill:
                at = max(at, datetime.fromisoformat(fill["occurred_at"]))
        at = max(at, self.model.last_at + timedelta(microseconds=1))
        if fill and pending["kind"] == "OPEN":
            facts = decode_execution(self.latest["execution"]).facts
            risks = [
                (
                    planned_loss(
                        D(row["price"]),
                        pending["initial_stop"],
                        pending["side"],
                        facts,
                        1,
                    ),
                    row["quantity"],
                )
                for row in fill.get("native_fills", [fill])
            ]
            if any(risk is None for risk, _ in risks) or sum(
                risk * quantity for risk, quantity in risks
            ) > D(POLICY["trade_loss_budget"]):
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

    def watch(self, body):
        event_id = body["technical"]["event_id"]
        self.record("watch", body, key=f"watch:{event_id}")

    def observe_offline(self, body, now):
        """Advance only technical facts. Pending fills must precede later model events."""
        technical = body["technical"]
        event_id = technical["event_id"]
        must_defer = self.claim or str(technical["trading_day"]) not in self.day_equity
        if not must_defer and self.deferred and event_id not in self.deferred:
            self.drain_deferred(now)
        if must_defer:
            if event_id not in self.deferred:
                self.record("deferred", body, key=f"deferred:{event_id}")
            elif self.deferred[event_id] != body:
                raise PilotError("SIMNOW_SHARED_DEFERRED_CONFLICT")
            return
        event = dict(technical, reconciled=False, admission=False,
                     remaining_net=None, base_net=None, layer_nets={},
                     round_loss=None, day_loss=None)
        self.record("observe", {**body, "technical": event, "known_at": now.isoformat()},
                    key=event_id)

    def drain_deferred(self, now):
        if self.claim:
            raise PilotError("SUBING_SIMNOW_UNKNOWN_ORDER")
        for event_id, body in list(self.deferred.items()):
            if str(body["technical"]["trading_day"]) not in self.day_equity:
                raise PilotError("SUBING_SIMNOW_PREVIOUS_DAY_UNRESOLVED")
            end = datetime.fromisoformat(body["technical"]["at"])
            if self.model and self.model.last_at >= end:
                # Earlier observations cannot be applied to the post-fill position.
                self.record("before_fill", {"event_id": event_id}, key=f"before-fill:{event_id}")
            else:
                self.observe_offline(body, now)

    def resume_execution(self, now):
        self.drain_deferred(now)
        # Only an unclaimed entry intent can be discarded. Exits remain obligations.
        if self.model and self.model.pending and self.model.pending["kind"] == "OPEN":
            self.resolve(now)
        self.resume_after = now

    def observe(self, body, sample, now):
        execution = decode_execution(body["execution"])
        bar = execution.bar
        if (self.model and self.model.last_at >= bar.bar_end) or (
            self.audit_through and bar.bar_end <= self.audit_through
        ):
            return
        if self.resume_after and bar.bar_end <= self.resume_after:
            self.observe_offline(body, now)
            return
        funds = sample["account"]
        side = self.model.side if self.model else None
        side = side or candidate_side(
            body["technical"]["m30"]
            or (self.model.latest_frame if self.model else None)
        )
        facts = execution.facts
        if self.volume_day != str(bar.trading_day):
            raise PilotError("SIMNOW_NATIVE_ORDER_SIZE_UNPROVEN")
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
            remaining = self.position_quantity * (
                direction_sign(side) * (bar.close - entry["price"]) * facts.multiplier
                - entry["open_fee"]
                - facts.fees.amount(fee_kind, bar.close, facts.multiplier)
            )
        reserve = self.volume.minimum * (
            required_margin(bar.close, facts, side)
            + facts.fees.amount("open", bar.close, facts.multiplier)
        )
        timely = (
            timedelta(0) <= now - bar.confirmed_at <= MAX_AGE
            and now - bar.bar_end <= MAX_AGE
        )
        day = str(bar.trading_day)
        day_loss = loss >= D(POLICY["daily_loss_budget"])
        if day_loss and day not in self.halted_days:
            self.record(
                "daily_loss",
                {
                    "day": day,
                    "equity": str(equity),
                    "observed_at": sample["observed_at"],
                },
                key=f"daily-loss:{day}",
            )
        event = dict(
            body["technical"],
            reconciled=True,
            remaining_net=str(remaining),
            base_net=str(remaining) if entry else None,
            layer_nets={},
            round_loss=bool(entry and remaining <= -D(POLICY["trade_loss_budget"])),
            day_loss=day in self.halted_days,
            admission=bool(
                timely
                and not entry
                and self.position_owner is None
                and day not in self.halted_days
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
        if self.market_pause or self.claim or not self.latest:
            return None
        if self.resume_after and datetime.fromisoformat(self.latest["technical"]["at"]) <= self.resume_after:
            return None
        if self.position_owner == HTDY:
            return self.prepare_htdy(sample, now)
        subing = self.prepare_subing(sample, now)
        if self.position_owner == SUBING:
            return subing
        htdy = self.prepare_htdy(sample, now)
        if subing and htdy:
            # Both owners read the same completed minute. The first confirmed
            # signal receives the allocation, with a stable tie break for equal times.
            return min(
                (subing, htdy),
                key=lambda order: (
                    datetime.fromisoformat(order["signal_known_at"]),
                    order["strategy"] != SUBING,
                ),
            )
        return subing or htdy

    def checkpoint_state(self, sample):
        return dict(
            observed_at=sample["observed_at"], contract=self.identity["contract"],
            run_id=self.identity["run_id"], strategies=[SUBING, HTDY],
            opening_order=self.opening_order, owner=self.position_owner,
            side=self.position_side, quantity=self.position_quantity,
            risk_policy_version=POLICY["version"], rejection=self.last_rejection,
            evaluations=self.evaluations, recovery_version="simnow_recovery_v4", roll_policy=ROLL_POLICY,
            resume_after=self.resume_after.isoformat() if self.resume_after else None,
            day_locked=sample["trading_day"] in self.halted_days,
        )

    def checkpoint(self, sample):
        """Only a reconciled execution cycle can attest to position ownership."""
        state = self.checkpoint_state(sample)
        with self.ledger.db:
            self.ledger.db.execute(
                "INSERT INTO pilot_checkpoint VALUES(1, ?) ON CONFLICT(slot) DO UPDATE SET payload=excluded.payload",
                (json.dumps(state, sort_keys=True),),
            )

    def deny(self, strategy, signal_id, reasons, now):
        if not reasons:
            return
        previous = self.last_rejection or {}
        if previous.get("signal_id") == signal_id and previous["reasons"] == reasons:
            return
        self.record("denial", dict(strategy=strategy, signal_id=signal_id,
                                  reasons=reasons, observed_at=now.isoformat()))

    def attribution(self, strategy, reasons, signal):
        risk = {"DAY_LOSS", "ROUND_LOSS", "FIXED_STOP", "DAY_END_NONPOSITIVE"}
        return dict(
            schema=1, strategy=strategy, run_id=self.identity["run_id"],
            strategy_version=HTDY_FORMULA if strategy == HTDY else self.model.version,
            formula_version=HTDY_FORMULA if strategy == HTDY else REGIME_RESEARCH_VERSION,
            profile=VERSION, risk_policy_version=POLICY["version"],
            execution_profile=self.identity.get("execution_profile"),
            opening_order=self.opening_order,
            trigger="RISK" if risk.intersection(reasons) else "STRATEGY",
            reasons=list(reasons), **signal,
        )

    def claim_order(self, action, now):
        if self.market_pause:
            raise PilotError("SIMNOW_MARKET_PAUSED")
        if (
            action["strategy"] == HTDY
            and self.model
            and self.model.pending
            and self.model.pending["kind"] == "OPEN"
        ):
            # The other strategy's opening was never sent. Clear it so it
            # cannot survive another owner's fill or restart.
            self.resolve(now)
        self.record("claim", action, key=f"claim:{action['decision_id']}")

    def prepare_subing(self, sample, now):
        pending = self.model.pending if self.model else None
        if not pending:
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
            raise PilotError("SUBING_SIMNOW_SINGLE_ALLOCATION_REQUIRED")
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
        quantity = self.order_quantity(kind)
        if opening:
            risk = planned_loss(price, pending["initial_stop"], side, facts, 1)
            fund = sample["account"]
            equity, free, margin = (
                D(fund[field]) for field in ("equity", "available", "margin")
            )
            reserve = quantity * (
                required_margin(price, facts, side)
                + facts.fees.amount("open", price, facts.multiplier)
            )
            denied = []
            if risk is None or risk * quantity > D(POLICY["trade_loss_budget"]):
                denied.append("ROUND_LOSS_BUDGET")
            if free < reserve:
                denied.append("INSUFFICIENT_FUNDS")
            if margin + reserve > equity * D(POLICY["margin_fraction"]):
                denied.append("MARGIN_LIMIT")
            if risk is not None and (
                self.day_equity[str(bar.trading_day)] - equity + risk * quantity
                > D(POLICY["daily_loss_budget"])
            ):
                denied.append("DAY_LOSS_BUDGET")
            if denied:
                self.deny(SUBING, pending["decision_id"], denied, now)
                self.resolve(now)
                return None
        return dict(
            strategy=SUBING,
            attribution=self.attribution(SUBING, pending["reasons"], self.pending_signal),
            signal_known_at=self.latest.get(
                "signal_known_at", bar.confirmed_at.isoformat()
            ),
            decision_id=pending["decision_id"],
            contract=self.identity["contract"],
            side=side,
            kind=kind,
            quantity=quantity,
            price=str(price),
            offset="OPEN" if opening else "CLOSE",
            claimed_at=now.isoformat(),
            bar_end=bar.bar_end.isoformat(),
        )

    def prepare_htdy(self, sample, now):
        execution = decode_execution(self.latest["execution"])
        bar, facts = execution.bar, execution.facts
        at = bar.bar_end.isoformat()
        if self.htdy_attempt_bar == at or not self.htdy_signal:
            return None
        observed = datetime.fromisoformat(sample["observed_at"])
        signal = (
            self.htdy_exit_signal or self.htdy_signal
            if self.position_owner == HTDY
            else self.htdy_signal
        )
        known = datetime.fromisoformat(signal["observed_at"])
        if (
            not timedelta(0) < now - observed <= MAX_AGE
            or now <= known
            or not timedelta(0) <= now - bar.bar_end <= MAX_AGE
            or bar.confirmed_at > now
            or bar.volume <= 0
        ):
            return None
        if not any(
            datetime.fromisoformat(start) <= now < datetime.fromisoformat(end)
            for start, end in self.latest["sessions"]
        ):
            return None
        funds = sample["account"]
        equity, available, margin = (
            D(funds[key]) for key in ("equity", "available", "margin")
        )
        day_loss = str(bar.trading_day) in self.halted_days or self.day_equity[
            str(bar.trading_day)
        ] - equity >= D(POLICY["daily_loss_budget"])
        if self.position_owner == HTDY:
            if self.htdy_exit_signal is None and not day_loss:
                return None
            side, kind = self.htdy_side, "CLOSE"
        else:
            if (day_loss and self.htdy_target and self.position_owner is None
                    and now - known <= MAX_AGE):
                self.deny(HTDY, signal["source_id"], ["DAY_LOSS"], now)
            if (
                self.position_owner is not None
                or not self.htdy_target
                or day_loss
                or now - known > MAX_AGE
                or (self.resume_after and datetime.fromisoformat(signal["bar_end"]) <= self.resume_after)
                or self.latest["technical"]["day_end_window"]
                or (self.knowledge_floor is not None and known <= self.knowledge_floor)
            ):
                return None
            side, kind = self.htdy_target, "OPEN"
        pending = dict(side=side, kind=kind)
        price = bar.close + facts.tick_size * direction_sign(order_direction(pending))
        price = max(facts.limit_down, min(facts.limit_up, price))
        quantity = self.order_quantity(kind)
        if kind == "OPEN":
            reserve = quantity * (
                required_margin(price, facts, side)
                + facts.fees.amount("open", price, facts.multiplier)
            )
            denied = []
            if available < reserve:
                denied.append("INSUFFICIENT_FUNDS")
            if margin + reserve > equity * D(POLICY["margin_fraction"]):
                denied.append("MARGIN_LIMIT")
            if denied:
                self.deny(HTDY, signal["source_id"], denied, now)
                return None
        reasons = ["HTDY_BUY" if side == "LONG" else "HTDY_SELL"] if kind == "OPEN" else []
        if kind == "CLOSE" and self.htdy_exit_signal is not None:
            reasons.append("HTDY_REVERSAL")
        if day_loss:
            reasons.append("DAY_LOSS")
        return dict(
            strategy=HTDY,
            attribution=self.attribution(HTDY, reasons, dict(
                signal_id=signal["source_id"], signal_known_at=known.isoformat(),
                input_hash=signal["input_hash"], signal_bar_end=signal["bar_end"],
                risk_observed_at=sample["observed_at"] if day_loss else None,
            )),
            signal_known_at=known.isoformat(),
            decision_id=f"htdy:{signal['source_id']}:{at}:{kind}",
            contract=self.identity["contract"],
            side=side,
            kind=kind,
            quantity=quantity,
            price=str(price),
            offset=kind,
            claimed_at=now.isoformat(),
            bar_end=at,
        )

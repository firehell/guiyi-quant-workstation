"""Historical research only. Pinned HTDY prefix inputs, Plus physical order matching and shared daily clearing."""

from collections import defaultdict, deque
from decimal import Decimal as D, localcontext
from dataclasses import replace
from pathlib import Path
from datetime import datetime, date, timedelta
import fcntl
import gc
import hashlib
import json
import gzip
import os
import sys
import subprocess
import traceback
import types
from htdy_portfolio import (
    OUTPUT,
    ROOT,
    PRODUCTS,
    open_risk,
    require,
    submitted_at,
    validate,
)

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packages/quant-core"))
sys.path.insert(0, str(ROOT / "services/quant-api"))
sys.path.append(os.environ["HTDY_API_LIB"])
from phase1_donchian_native import (
    ChannelLeg,
    ChannelRun,
    MINUTE,
    local,
    run_engine,
    NativeConfig,
    preflight,
    bundle_access,
    GUIDED_PRODUCTS,
    digest,
    rollover_code_digest,
)
from phase1_paired_native import execution_calendar
from htdy_portfolio_risk import Pause, opening_filter, physical_atr
from app.backtest_center.native_products import index_combination_admitted
from app.backtest_center.native_signal_bars import intraday_endpoints
from app.backtest_center.rollover_trial import (
    init_account,
    settlement_attribution,
    _require,
)
from app.backtest_center.native_plus import CheckedRun, LicenseChannel, SubmissionPrice
from app.backtest_center.plus_reconcile import money, raw_money, MONEY_CONTEXT
from app.backtest_center.bd_account import BDWitness
from app.backtest_center.codec import encode
from app.backtest_center.rollover_native import NativeRollover
from app.backtest_center.plus_costs import _minimum_order_bounds, _verify_order_budgets
from app.backtest_center import ao_delivery

# SHA-256 over [signal identity, per-contract minute/cost identities, bundle, engine, rollover].
# These cover the previous 24 independently audited histories, no prior single-run results required.
PINS = {
    "al.5m": "99f27e347913f3b7b21ed4983535c933393d7addf747d17b10d71e284b246313",
    "al.15m": "8da8977ad3f37c228b68ab9c0f5cc57fd364c53b69b2fde835f2a72c474ef3c1",
    "al.30m": "a5173f61135cfd26e77003453ef0cc02700c1e30f7dcddfd262df911734a9f35",
    "al.60m": "b448b290ba84f9702043e90847219da6a4be6b708e59af0a9e1bcd8feb5f1703",
    "oi.5m": "73970bdc848258e4f4fc0944958973801f403bfd1aa72f271446944e05964f92",
    "oi.15m": "a002b16619ea18e38329f081db2e17c736ba1c79de3b58e041f4ef8e649c36d2",
    "oi.30m": "86835fabaa403548e58ecf7f414280e262b78ebe21c854fa31049ff92debabaf",
    "oi.60m": "3d421d58a072240ab36e1569aca63af01f09901366d605658f915b06f757e710",
    "pk.5m": "6aa5897acdf9e2f5bd4f1c5460006e56fb03a9a5bee168af0563d8a10c702af5",
    "pk.15m": "97788ed424a47e38f1cd37e54071f8411f98e9d6fce2b2d57b8ef4e79d25e00e",
    "pk.30m": "4fb9027c56df9b6012a08284301ace66a905de7a66ccee1f03e78ff8e4fce3b0",
    "pk.60m": "bb0a08088f8b83b8a71110997d05fbcfe5a71345d085a4914c2a5a7fc544b02c",
    "ta.5m": "7bbff5ac1a64dd7623012368cb80a118f0d5c54e332312c10989b8199bdcfeca",
    "ta.15m": "f7cf1be01cd1a527e060ecc91b2afc02d9b76978c4b02bffd7f697988d1dd5c8",
    "ta.30m": "5c91126ac7c85bd18ddbbd67b32061fa99966e64b073f04acda9238f511fb344",
    "ta.60m": "6ffd9b058768816d79c1efabf7e197ec43ded711c4b2d70abf383bafe521ac74",
    "ur.5m": "05234e6e5f3eaa46baafb539fbe42421be4c2175ab8ef5ab4d7010102aaeb5d1",
    "ur.15m": "1c65e98c589e230de4dc6234b22e3379f24aefb4a54be1996e7092108635895c",
    "ur.30m": "7e790bf54d3317e27fd8ae0d4594131f6fe752ffe89f311a1f8c41b02a55faad",
    "ur.60m": "5260ff644c7fc8da0e35154e83f5a9bc604651afaad3dc4156d65fefdb15acdc",
    "zn.5m": "47171f39f440b2229dd55ea7f39a963303bb69291d7083c1a0c12ff1ac80975a",
    "zn.15m": "491cba8d83f0b9e83f43f64b5cb07b3a4bbcc496c112b9ad44404ffe45b6ad64",
    "zn.30m": "363e31dc8db5173905d2c3cf757ece4e7ef5cee9b24c0da3728c06cc11555a10",
    "zn.60m": "2c3619356c8285e7dad7f619695b786317b984766f88d5ed3cf08d002685931a",
}
INPUT = ROOT / "output/htdy-six-periods-20261216"
TERMS = ROOT / "output/htdy60-43-3y-20261215"
bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
day = date.fromisoformat


def hashfile(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


TERMS_SHA = "bc86da32e29df04ba5940c33454fa133d1ee589c6f4aeaf1dc1ed36f23d0c3ed"


def archived_contract():
    # Import the exact historical validator at commit b17bc249 from the checked bytes,
    # never the current branch's replacement or any executable found at an arbitrary data path.
    path = TERMS / "archive_cost.py"
    require(path.resolve() == path and path.stat().st_size <= 2_000_000)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == TERMS_SHA)
    mod = types.ModuleType("app.backtest_center.htdy_archive")
    mod.__file__ = str(path)
    mod.__package__ = "app.backtest_center"
    sys.modules[mod.__name__] = mod
    exec(compile(raw, str(path), "exec"), mod.__dict__)
    return mod


archive = archived_contract()


def terms(cfg, packet):
    c = cfg.contract
    days = execution_calendar(cfg, packet)
    path = archive.reviewed_cost_path(c, historical=True)
    _require(
        path and path.is_file() and path.resolve().parent == TERMS / "inputs",
        "MISSING_HISTORICAL_COST",
    )
    x = archive.DatedCosts.load(path, c, days, signal_frequency=cfg.signal_frequency)
    _require(
        (
            GUIDED_PRODUCTS[cfg.product].exchange == "SHFE"
            and x.order_policy == archive.HISTORICAL_LIMIT_POLICY
        )
        or GUIDED_PRODUCTS[cfg.product].exchange == "CZCE",
        "LIMIT_UNVERIFIED",
    )
    return x


def limits(cfg, packet, x):
    days = execution_calendar(cfg, packet)
    if x.order_policy == archive.HISTORICAL_LIMIT_POLICY:
        return {d: (1, 1, 1, None) for d in days}
    ex = GUIDED_PRODUCTS[cfg.product].exchange.lower()
    evidence = json.loads(x.path.read_bytes())["evidence"]
    order = evidence[ex + "_market_order_quantity"]
    b = {d: _minimum_order_bounds(x.rows[d], order, cfg.contract, d) for d in days}
    _verify_order_budgets(
        cfg.contract,
        x.rows,
        order,
        evidence[ex + "_order_report_fee"],
        cfg.signal_frequency,
        czce_daily_limit_evidence=evidence.get("czce_daily_opening_limit"),
        minimum_market_bounds=b,
        verified_sessions=packet.sessions,
    )
    return {
        d: (
            *b[d],
            int(D(x.rows[d]["max_order_quantity"]))
            if x.rows[d]["max_order_quantity"] is not None
            else None,
        )
        for d in days
    }


def validate_bars(cfg, packet, part):
    ends = intraday_endpoints(packet.sessions, cfg.signal_frequency)
    expected = {
        local(datetime.fromisoformat(t)): tuple(map(D, prices))
        for t, *prices in part["signal_bars"]
    }
    rows = []
    for m in packet.minutes.values():
        if m.session.day > day(part["end"]):
            break
        rows.append(m)
        if m.end in ends:
            prices = (
                rows[0].open,
                max(q.high for q in rows),
                min(q.low for q in rows),
                rows[-1].close,
            )
            _require(expected.pop(m.end, None) == prices, "MDS_NATIVE_MISMATCH")
            rows.clear()
    _require(not rows and not expected, "MDS_INCOMPLETE")


def prepare(p, freq, capital):
    _require(index_combination_admitted(p, "htdy_60m", freq), "INDEX_NOT_ADMITTED")
    path = INPUT / freq / (p + ".json")
    require(path.resolve() == path and path.stat().st_size <= 100_000_000)
    data = json.loads(path.read_bytes())
    s = data["payload"]
    _require(
        digest(s) == data["sha256"]
        and p == s["product"]
        and freq == s["frequency"]
        and s["since"] == "2023-12-03"
        and s["through"] == "2026-12-02"
        and len(s["rank1"]) == 726,
        "INPUT_CHANGED",
    )
    specs = []
    for part in s["segments"]:
        contract = part["contract"]
        cfg = NativeConfig(
            contract,
            day(part["warmup"]),
            day(part["start"]),
            day(part["through"]),
            capital,
            D(1),
            1,
            "historical",
            signal_frequency=freq,
            strategy_id="htdy_" + freq + "_prefix_research",
            minimum_order_size=True,
        )
        sessions = {
            d: w
            for d, w in s["sessions"].items()
            if part["warmup"] <= d <= part["through"]
        }
        packet = preflight(cfg, bundle, sessions=sessions)
        t = terms(cfg, packet)
        validate_bars(cfg, packet, part)
        specs.append((cfg, packet, t))
    _require(
        len(set(c.contract for c, _, _ in specs)) == len(specs), "REPEATED_CONTRACT"
    )
    return s, data["sha256"], specs


class HTDYLeg(ChannelLeg):
    def __init__(self, manager, index, config, packet, costs, through):
        self.manager, self.index, self.config = manager, index, config
        self.contract, self.packet, self.costs, self.through = (
            config.contract,
            packet,
            costs,
            through,
        )
        self.execution_days = execution_calendar(config, packet)
        self.engine_start = self.execution_days[0]
        self.initial_session = next(
            s.start for s in packet.sessions if s.day >= config.start
        )
        self.orders, self.fills, self.attempts, self.markers, self.bars = (
            {},
            [],
            [],
            [],
            [],
        )
        self.visited = iter(
            m.end for m in packet.minutes.values() if m.session.day >= self.engine_start
        )
        self.limits = limits(config, packet, costs)
        s = manager.inputs
        self.stream = deque()
        expected = {
            local(datetime.fromisoformat(r[0])): tuple(map(D, r[1:]))
            for r in s["segments"][index]["signal_bars"]
        }
        for i, c, signal in s["signals"]:
            if c != self.contract:
                continue
            r = s["history"][i]
            at = local(datetime.fromisoformat(r[0]))
            _require(
                expected.get(at) == tuple(map(D, r[2:6])),
                "BAR_OWNERSHIP_PRICE_MISMATCH",
            )
            self.stream.append((at, signal))
        self.warmup = sum(t < self.initial_session for t in expected)
        _require(self.warmup >= 32, "WARMUP")
        self.pending = self.exit = self.flat_at = self.previous_quote = None
        self.opened = {}

    def advance_signals(self, at, active):
        while self.stream and self.stream[0][0] + self.manager.parent.delay < at:
            end, signal = self.stream.popleft()
            if not active or not signal:
                continue
            if self.index:
                flat = self.manager.rollovers[self.index - 1]["old_flat_at"]
                if flat is None or end <= datetime.fromisoformat(flat):
                    continue
            self.pending = None
            if len(signal) != 1:
                continue
            side = 1 if signal[0] == "buy" else -1
            if self.witness.side == -side and not self.exit:
                self.exit = self.attempt(
                    "REVERSE_CLOSE", end, end + self.manager.parent.delay, -side, at
                )
            allowed = self.manager.direction in (
                "both",
                "long_only" if side == 1 else "short_only",
            )
            if allowed and (not self.witness.side or self.exit):
                self.pending = self.attempt(
                    "SIGNAL_OPEN", end, end + self.manager.parent.delay, side, at
                )

    def submit(self, minute, attempt, opening):
        from rqalpha import api

        at, d, side = minute.end, minute.session.day, attempt["side"]
        qtime, ref = self.previous_quote
        _require(
            qtime < at
            and (not self.witness.quantity() if opening else self.witness.side == side),
            "ORDER_STATE",
        )
        lo, cl, hi, cap = self.limits[d]
        qty = lo if opening else self.witness.quantity()
        if opening and ao_delivery.opening_prohibited(self.contract, d, at):
            attempt["reason"] = "AO_DELIVERY_OPEN_BLOCKED"
            return
        _require(
            ao_delivery.order_quantity_valid(self.contract, d, qty),
            "AO_DELIVERY_QUANTITY",
        )
        if opening and (
            getattr(self.costs, "delivery_adjustment_close_only_day", None) == d
            or cap is not None
            and self.opened.get(d, 0) + qty > cap
        ):
            attempt["reason"] = "OPEN_LIMIT"
            return
        _require((lo if opening else cl) <= qty <= hi, "QUANTITY_LIMIT")
        buying = (side == 1) == opening
        effect = (
            "OPEN"
            if opening
            else ("CLOSE_TODAY" if self.witness.lots[0].day == d else "CLOSE")
        )
        child = dict(
            candidate_open_at=at.isoformat(),
            candidate_bar_end=(at + MINUTE).isoformat(),
            side="BUY" if buying else "SELL",
            direction="LONG" if side == 1 else "SHORT",
            position_effect=effect,
            quantity=qty,
            filled=0,
            sleeve="htdy",
            reference_known_at=qtime.isoformat(),
            order_reference_price=str(ref),
            free_cash_before=str(self.manager.account.cash),
            intent_created_at=attempt["intent_created_at"],
            ready_after=attempt["ready_after"],
            bounds=self.limits[d],
        )
        attempt.update(trading_day=d.isoformat(), contract=self.contract)
        attempt["orders"].append(child)
        frozen = ref
        args = {}
        if self.costs.order_policy == archive.HISTORICAL_LIMIT_POLICY:
            from rqalpha.model.order import LimitOrder

            facts = self.packet.days[d]
            frozen = facts.limit_up if buying else facts.limit_down
            _require(not frozen % self.tick, "LIMIT_GRID")
            args["style"] = LimitOrder(float(frozen))
            child["order_limit_price"] = str(frozen)
        with self.board.freeze(self.contract, ref):
            if opening:
                order = (api.buy_open if buying else api.sell_open)(
                    self.contract, qty, **args
                )
            else:
                order = (api.buy_close if buying else api.sell_close)(
                    self.contract, qty, close_today=effect == "CLOSE_TODAY", **args
                )
        if not order:
            child["status"] = "NATIVE_ORDER_REJECTED"
            return
        _require(
            not isinstance(order, list)
            and local(order.datetime) == at
            and order.order_book_id == self.contract
            and order.quantity == qty,
            "ORDER_IDENTITY",
        )
        child.update(
            native_order_at=at.isoformat(),
            native_order_id=str(order.order_id),
            native_frozen_price=raw_money(frozen, order.frozen_price),
        )
        self.orders[order.order_id] = order, child, attempt


class MultiBoard(SubmissionPrice):
    def get_last_price(self, contract):
        if self.override and self.override[0] != contract:
            return self.native.get_last_price(contract)
        return super().get_last_price(contract)


class Leg(HTDYLeg):
    def submit(self, minute, attempt, opening):
        self.manager.parent.queue.append(
            (opening, self.config.product, self, minute, attempt, self.previous_quote)
        )

    def dispatch(self, minute, attempt, opening, quote):
        current = self.previous_quote
        self.previous_quote = quote
        try:
            super().submit(minute, attempt, opening)
        finally:
            self.previous_quote = current


class Sleeve(ChannelRun):
    leg_type = Leg

    def positions(self):
        return {k: v for k, v in self.parent.positions().items() if k in self.terms}


class Shared(CheckedRun):
    def __init__(self, books, snap, stream):
        self.delay = timedelta(seconds=snap["delay"])
        self.capital = self.risk_equity = D(snap["capital"])
        self.committed = D(0)
        self.occupied = set()
        self.pause = Pause(self.capital)
        self.realized = []
        self.atr = {}
        if snap["risk_policy"] in ("atr_fixed", "atr_equity"):
            for book in books.values():
                for part in book.inputs["segments"]:
                    self.atr[part["contract"]] = physical_atr(
                        part["signal_bars"], snap["delay"]
                    )
        self.books = books
        self.snapshot = snap
        self.stream = stream
        lead = books["al"]
        self.config, self.packet, self.engine_start = (
            lead.config,
            lead.packet,
            lead.engine_start,
        )
        self.license_channel = LicenseChannel()
        self.error = self.interruption = self.native_checkpoint = None
        self.started = False
        self.terms = {k: v for b in books.values() for k, v in b.terms.items()}
        self.legs = [leg for b in books.values() for leg in b.legs]
        self.refs = {leg.contract: leg for leg in self.legs}
        self.costs = self
        self.queue = []
        self.fills = []
        self.daily = []
        self.native_daily_equity = {}
        self.schedules = defaultdict(lambda: defaultdict(list))
        self.last_inv = {}
        self.previous = self.capital
        self.cursor = 0
        self.last_min = None
        self.steps = 0
        self.cash_min = self.capital
        self.open_reserve = D(0)
        _require(len(self.refs) == len(self.terms) == len(self.legs), "DUP_CONTRACT")
        for p, b in books.items():
            b.parent = self
            _require(
                b.execution_days == lead.execution_days
                and list(b.days) == list(lead.days)
                and len(b.days) == 726,
                "DAY_SET",
            )
            for leg in b.legs:
                for day in leg.execution_days:
                    self.schedules[day][p].append(leg)

    def verify_unchanged(self):
        for b in self.books.values():
            b.verify_unchanged()

    @property
    def account(self):
        return self.env.get_account(self.config.contract)

    def positions(self):
        out = {}
        for q in self.account.get_positions():
            if not q.quantity:
                continue
            _require(
                q.order_book_id in self.refs
                and q.order_book_id not in out
                and q.direction.name in ("LONG", "SHORT"),
                "INVALID_POSITION",
            )
            out[q.order_book_id] = int(q.quantity) * (
                1 if q.direction.name == "LONG" else -1
            )
        return out

    def checked(self, func):
        def logged(*args):
            try:
                return func(*args)
            except Exception as e:
                print(
                    "callback",
                    func.__name__,
                    type(e).__name__,
                    getattr(e, "code", ""),
                    self.last_min,
                    [
                        (Path(x.filename).name, x.lineno)
                        for x in traceback.extract_tb(e.__traceback__)[-7:]
                    ],
                )
                raise

        return super().checked(logged)

    def init(self, ctx):
        init_account(self, self.legs, self.terms, allow_expiry=True)
        _require(
            (self.env.config.base.start_date, self.env.config.base.end_date)
            == (self.engine_start, max(self.packet.days)),
            "CLOCK",
        )
        self.board = MultiBoard(self.board.native)
        self.env.set_price_board(self.board)
        self.env.data_proxy._price_board = self.board
        for b in self.books.values():
            b.env = self.env
            b.board = self.board
            b.router = self.router
            b.started = True
            _require(b.account is self.account, "SHARED_ACCOUNT")
            for leg in b.legs:
                leg.board = self.board
                leg.witness = BDWitness(self.capital, leg.contract, leg.multiplier)
        self.started = True
        print("init", len(self.legs), self.engine_start, len(self.schedules))

    def before_bar(self, event):
        at = local(self.env.calendar_dt)
        for b in self.books.values():
            leg = b.legs[b.active]
            if leg.orders:
                leg.guard(at)

    def fill(self, event):
        b = self.refs[event.trade.order_book_id].manager
        b.fill(event)
        self.fills.append(b.fills[-1])
        if b.fills[-1]["position_effect"] != "OPEN":
            closed = self.refs[event.trade.order_book_id].witness.trades[-1]
            _require(
                closed["native_exit_id"] == b.fills[-1]["native_trade_id"],
                "CLOSE_UNPROVEN",
            )
            self.realized.append(
                (closed["exit_at"], closed["contract"], D(closed["net_pnl"]))
            )

    def handle_bar(self, ctx, bars):
        at = local(self.env.calendar_dt)
        day = self.env.trading_dt.date()
        _require(self.last_min is None or at > self.last_min, "TIME_REVERSED")
        self.last_min = at
        self.steps += 1
        self.queue.clear()
        for p, legs in self.schedules[day].items():
            if at not in legs[0].packet.minutes:
                continue
            b = self.books[p]
            planned = b.days[day]
            oldleg = b.legs[b.active]
            present = [(leg, leg.verify_bar(at, bars[leg.contract])) for leg in legs]
            if planned is not oldleg and not b.positions() and not oldleg.orders:
                last = (
                    oldleg.fills[-1]
                    if oldleg.fills and oldleg.fills[-1]["role"] == "ROLL_CLOSE_OLD"
                    else None
                )
                switch = datetime.fromisoformat(b.rollovers[b.active]["switch_at"])
                b.handoff(max(switch, oldleg.flat_at or switch), last)
            for leg, minute in present:
                active = leg.index == b.active
                leg.drive(minute, active, active and planned is not leg)
        for opening, p, leg, m, a, q in sorted(self.queue, key=lambda row: row[:2]):
            if opening:
                # Only the preceding account mark and prior quote are eligible for sizing.
                # Same-clock entries reserve sequentially. A requested exit frees no capital yet.
                qty = leg.limits[day][0]
                price = q[1] + leg.tick * leg.config.slippage_ticks
                rate = leg.rates[day]["margin" if a["side"] == 1 else "short_margin"]
                reason = open_risk(
                    qty=qty,
                    exposure=len(self.occupied),
                    limit=self.snapshot,
                    rate=rate,
                    price=price,
                    units=leg.multiplier,
                    capital=self.risk_equity,
                    committed=self.committed,
                )
                if not reason:
                    atr = self.atr.get(leg.contract, {}).get(
                        datetime.fromisoformat(a["signal_bar_end"])
                    )
                    reason = opening_filter(
                        self.snapshot["risk_policy"],
                        p,
                        self.occupied,
                        atr,
                        qty,
                        leg.multiplier,
                        self.previous,
                        self.pause,
                        a,
                    )
                if reason:
                    a.update(
                        reason=reason,
                        contract=leg.contract,
                        trading_day=str(day),
                        estimated_margin=str(price * qty * leg.multiplier * rate),
                        prior_equity=str(self.risk_equity),
                        committed=str(self.committed),
                    )
                    continue
            leg.dispatch(m, a, opening, q)
            if opening and submitted_at(a, at):
                self.committed += price * qty * leg.multiplier * rate
                self.occupied.add(p)
        account = self.account
        eq = money(D(str(account.total_value)))
        margin = money(D(str(account.margin)))
        cash = money(D(str(account.cash)))
        frozen = money(D(str(account.frozen_cash)))
        self.cash_min = min(self.cash_min, cash)
        self.open_reserve = max(self.open_reserve, frozen)
        _require(cash >= 0 and margin >= 0 and eq > 0 and frozen >= 0, "CASH_OR_MARGIN")
        held = ",".join(
            p for p, b in self.books.items() if b.legs[b.active].witness.side
        )
        self.risk_equity = eq
        self.committed = margin + frozen
        self.occupied = {
            p
            for p, b in self.books.items()
            if b.legs[b.active].witness.side or b.legs[b.active].orders
        }
        self.stream.write(
            f"{at.isoformat()}|{day}|{eq}|{margin}|{cash}|{frozen}|{held}\n"
        )

    def reconcile(self, d, settled):
        eq = self.capital
        mg = mtm = D(0)
        pos = {}
        margins = {}
        marks = {}
        for p, b in self.books.items():
            leg = b.legs[b.active]
            w = leg.witness
            facts = leg.packet.days[d]
            price = facts.settlement if settled else facts.pre_settlement_close
            key = "short" if w.side < 0 else "long"
            rate = (
                D(leg.costs.margin_at_settlement[d][key + "_margin_ratio"])
                if settled
                else leg.rates[d]["short_margin" if w.side < 0 else "margin"]
            )
            if w.quantity():
                if settled:
                    w.average = price
                pos[leg.contract] = w.quantity() * w.side
                mtm += (price - w.average) * leg.multiplier * pos[leg.contract]
            margins[p] = money(rate * price * w.quantity() * leg.multiplier)
            marks[p] = [str(price), str(rate), str(w.quantity() * w.side)]
            mg += margins[p]
            eq += w.equity(price) - self.capital
        _require(pos == self.positions(), "POSITION_MISMATCH")
        a = self.account
        native = {
            k: raw_money(value, getattr(a, k), account=True)["repr"]
            for k, value in [
                ("total_value", eq),
                ("margin", mg),
                ("cash", eq - mtm - mg),
                ("frozen_cash", D(0)),
            ]
        }
        return dict(
            equity=money(eq),
            margin=mg,
            cash=money(eq - mtm - mg),
            native=native,
            positions=pos,
            per_margin=margins,
            prices=marks,
        )

    def pre_settlement(self, event):
        day = self.env.trading_dt.date()
        _require(
            all(b.days[day] is b.legs[b.active] for b in self.books.values())
            and not any(leg.orders for leg in self.legs),
            "UNFINISHED_ROLLOVER",
        )
        self.pre = self.reconcile(day, False)
        for legs in self.schedules[day].values():
            for leg in legs:
                _require(day != leg.expiry or not leg.witness.quantity(), "EXPIRY")
                self.router.routes[leg.contract].begin_settlement(day, leg.instrument)

    def post_settlement(self, event):
        day = self.env.trading_dt.date()
        a = self.reconcile(day, True)
        self.risk_equity = a["equity"]
        self.committed = a["margin"]
        self.native_daily_equity[str(day)] = a["native"]["total_value"]
        fills = self.fills[self.cursor :]
        self.cursor = len(self.fills)
        pnl = {}
        details = {}
        for p, legs in self.schedules[day].items():
            marks = [
                dict(
                    contract=leg.contract,
                    quantity=a["positions"].get(leg.contract, 0),
                    settlement=str(leg.packet.days[day].settlement),
                    previous_settlement=str(leg.packet.days[day].previous_settlement),
                )
                for leg in legs
            ]
            pnl[p] = settlement_attribution(
                marks, fills, self.last_inv, multiplier=legs[0].multiplier
            )
            details[p] = marks
        _require(
            self.previous + sum(pnl.values()) == a["equity"] and a["cash"] >= 0,
            "ATTRIBUTION",
        )
        self.last_inv = a["positions"]
        self.previous = a["equity"]
        triggers = (
            self.pause.settle(a["equity"], [pnl for _, _, pnl in sorted(self.realized)])
            if self.snapshot["risk_policy"] == "pause"
            else []
        )
        self.realized.clear()
        self.daily.append(
            dict(
                day=str(day),
                at=local(self.env.calendar_dt).isoformat(),
                pre=self.pre,
                after=a,
                changes=pnl,
                marks=details,
                pause_triggers=triggers,
                pause_remaining=self.pause.remaining,
            )
        )
        for r in self.router.routes.values():
            r._settling = None
        if len(self.daily) % 100 == 0:
            print(day, len(self.daily), self.steps, len(self.fills))

    def result(self, native):
        analysis = NativeRollover._verify_analysis(self, native)
        _require(
            len(self.daily) == 726
            and all(
                next(leg.visited, None) is None and not leg.orders for leg in self.legs
            ),
            "INCOMPLETE",
        )
        trades = []
        for b in self.books.values():
            _require(
                b.active == len(b.legs) - 1
                and all(r["old_flat_at"] for r in b.rollovers),
                "ROLL",
            )
            leg = b.legs[-1]
            trades.extend(x for leg in b.legs for x in leg.witness.trades)
            trades.extend(
                leg.witness.marked(
                    datetime.fromisoformat(self.daily[-1]["at"]),
                    leg.packet.days[max(b.days)].settlement,
                )
            )
        return dict(
            analysis=analysis,
            daily=self.daily,
            trades=trades,
            fills=self.fills,
            attempts=[a for leg in self.legs for a in leg.attempts],
            rolls={p: b.rollovers for p, b in self.books.items()},
            steps=self.steps,
            min_cash=self.cash_min,
            max_frozen=self.open_reserve,
        )


def execute(group, params, source, identity):
    t = params["slip"]
    label = group + str(t)
    snap = dict(
        params,
        capital=str(params["capital"]),
        policy="shared_htdy_prefix_research_v2",
        reservation_policy="native_accepted_open_v1",
        group=group,
        **identity,
        source="isolated_flat_research",
        inputs={},
        execution_slices={},
        since="2023-12-03",
        through="2026-12-02",
    )
    for p, (s, pin, specs) in source.items():
        slices = [
            [c.contract, m.slice_hash, fees.rows_sha256, fees.artifact_sha256]
            for c, m, fees in specs
        ]
        snap.setdefault("bundle_revision", specs[0][1].dataset_revision)
        snap.setdefault("engine", specs[0][1].compatibility)
        _require(
            all(
                m.dataset_revision == snap["bundle_revision"]
                and m.compatibility == snap["engine"]
                for c, m, f in specs
            ),
            "BUNDLE_REVISION",
        )
        _require(
            PINS[p + "." + params["frequencies"][p]]
            == digest(
                [pin, slices, snap["bundle_revision"], snap["engine"], snap["rollover"]]
            ),
            "SNAPSHOT_DRIFT",
        )
        snap["inputs"][p] = pin
        snap["execution_slices"][p] = slices
    snap["input_sha256"] = digest(snap["inputs"])
    uid = digest(snap)
    dest = OUTPUT
    require(dest == dest.resolve())
    dest.mkdir(exist_ok=True, parents=True)
    prefix = dest / (label + "-" + uid)
    path = prefix.with_suffix(".minutes.gz")
    report = prefix.with_suffix(".json.gz")
    lock_path = prefix.with_suffix(".lock")
    require(all(not p.is_symlink() for p in (lock_path, path, report)))
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if report.exists():
            with gzip.open(report) as f:
                old = json.load(f)
            require(
                digest(old["snapshot"]) == old["run_id"] == uid
                and digest(old["result"]) == old["sha"]
                and hashfile(path) == old["result"]["minute_sha"],
                "CORRUPT_ARCHIVE",
            )
        else:
            print("starting", label, uid[:10])
            books = {}
            for p in PRODUCTS:
                s, pin, specs = source[p]
                specs = [
                    (
                        replace(
                            c,
                            slippage_ticks=t,
                            commission_multiplier=D(params["commission"]),
                        ),
                        m,
                        f,
                    )
                    for c, m, f in specs
                ]
                cfg = replace(specs[0][0], end=day(s["through"]))
                books[p] = Sleeve(
                    cfg,
                    uid,
                    specs,
                    {c.contract: f for c, m, f in specs},
                    s["segments"],
                    s["rank1"],
                    snap,
                    lambda _: None,
                    params=(),
                    direction=params["modes"][p],
                    inputs=s,
                )
            tmp = prefix.with_suffix(".part-" + str(os.getpid()))
            with gzip.open(tmp, "xt", compresslevel=2) as fh:
                run = Shared(books, snap, fh)
                result = run_engine(run)
            tmp.replace(path)
            result["minute_sha"] = hashfile(path)
            result = json.loads(json.dumps(result, default=str, allow_nan=False))
            with gzip.open(tmp, "xt", compresslevel=3) as f:
                f.write(
                    encode(
                        dict(
                            run_id=uid, snapshot=snap, result=result, sha=digest(result)
                        )
                    )
                )
            tmp.replace(report)
            print(
                "verified",
                label,
                run.steps,
                len(run.fills),
                run.daily[-1]["after"]["equity"],
            )
    print("DONE", label, uid)


def main():
    code = Path(__file__).parent
    identity = dict(
        git=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        script=hashfile(Path(__file__)),
        runner=hashfile(code / "htdy_portfolio.py"),
        adapters={
            p: hashfile(code / p)
            for p in (
                "phase1_donchian_native.py",
                "phase1_paired_native.py",
                "phase1_donchian_model.py",
                "htdy_portfolio_risk.py",
            )
        },
        terms_code=TERMS_SHA,
        rollover=rollover_code_digest(),
    )
    configs = json.loads(sys.argv[1])
    require(
        all(
            validate(params) == params and group in ("A", "B", "C", "D", "U")
            for group, params in configs
        )
    )
    initial = configs[0][1]
    with bundle_access(bundle):
        source = {}
        for p in PRODUCTS:
            freq = initial["frequencies"][p]
            source[p] = prepare(p, freq, D(initial["capital"]))
            print("prepared", p, freq, len(source[p][2]))
        for group, params in configs:
            require(
                group in ("A", "B", "C", "D", "U")
                and params["frequencies"] == initial["frequencies"]
                and params["capital"] == initial["capital"]
            )
            execute(group, params, source, identity)
            gc.collect()


if __name__ == "__main__":
    try:
        with localcontext(MONEY_CONTEXT):
            main()
    except Exception as exc:
        print(
            "STOP",
            type(exc).__name__,
            getattr(exc, "code", ""),
            [
                (Path(x.filename).name, x.lineno)
                for x in traceback.extract_tb(exc.__traceback__)[-7:]
            ],
        )
        sys.exit(1)

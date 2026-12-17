"""Isolated LXJ study. Launch with the API interpreter, execute under native Plus."""

import argparse
from dataclasses import replace
import json
import os
import sys
import sysconfig
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/lxj-original"
DAY = date.fromisoformat


def launch():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    settings, _ = profile(runtime_directory() / PROFILE)
    exe = settings["GUIYI_BACKTEST_PLUS_PYTHON"]
    env = dict(os.environ, **{k: settings[k] for k in PLUS})
    env.update(HTDY_API_LIB=sysconfig.get_path("purelib"), OPENBLAS_NUM_THREADS="1")
    os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]], env)


if __name__ == "__main__" and "--native" not in sys.argv:
    launch()

from app.backtest_center.codec import digest, encode
from app.backtest_center.plus_inputs import NativeConfig, preflight, MINUTE
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.native_products import GUIDED_PRODUCTS, CFFEX_INDEX_PRODUCTS
from app.backtest_center.rollover_trial import _require
from app.backtest_center import ao_execution, ec_reviewed, ec_transition, ao_delivery
from app.backtest_center.plus_costs import reviewed_cost_path
from app.market_data.operational_universe import load_operational_products
from htdy_portfolio_native import archive, limits as archived_limits, bundle
from newow_period_native import dated_costs, period_limits, execution_calendar

LIMIT_POLICIES = {
    archive.HISTORICAL_LIMIT_POLICY,
    ao_execution.POLICY,
    ec_reviewed.POLICY,
    *ec_transition.LIMIT_ORDER_POLICIES,
}


# These certificates bound daily lots, not signal timing. Enforce the
# certified count independently on every opening, even rejected orders.
BOUNDED = {"ao", "ec", "j", "lc", "ps", "sc"}


def terms(cfg, packet):
    if cfg.product in BOUNDED:
        cfg = replace(cfg, signal_frequency="15m")

    days = execution_calendar(cfg, packet)
    c, p = cfg.contract, cfg.product
    path = archive.reviewed_cost_path(c, historical=True)
    if (
        p not in ("ao", "ec")
        and path
        and path.is_file()
        and (
            GUIDED_PRODUCTS[p].exchange in ("SHFE", "INE")
            or p
            in (
                "ap",
                "c",
                "cf",
                "cj",
                "fg",
                "m",
                "ma",
                "oi",
                "pk",
                "pp",
                "sa",
                "sm",
                "sr",
                "ta",
                "ur",
                "v",
            )
            or reviewed_cost_path(c, minimum_order_size=True) is None
        )
    ):
        x = archive.DatedCosts.load(
            path, c, days, signal_frequency=cfg.signal_frequency
        )
        _require(
            (
                GUIDED_PRODUCTS[p].exchange in ("SHFE", "INE")
                and x.order_policy == archive.HISTORICAL_LIMIT_POLICY
            )
            or (
                GUIDED_PRODUCTS[p].exchange in ("DCE", "CZCE")
                and x.order_policy
                in (
                    None,
                    archive.CZCE_MINIMUM_OPEN_POLICY,
                    archive.DCE_MINIMUM_OPEN_POLICY,
                )
            ),
            "UNPROVEN_ORDER_POLICY",
        )
        return x, archived_limits(cfg, packet, x)
    x = dated_costs(bundle, cfg, packet)
    if x.order_policy in LIMIT_POLICIES:
        bounds = {
            d: (
                *(x.minimum_market_bounds[d] if x.minimum_market_bounds else (1, 1, 1)),
                x.opening_budget.days[d][1] if x.opening_budget else None,
            )
            for d in days
        }
    else:
        lim, close, caps = period_limits(cfg, packet, x, days)
        bounds = {d: (lim[d][0], close[d], lim[d][1], caps[d]) for d in days}
    return x, bounds


def mapping(p, years):
    path = OUT / f"{years}y" / "selection" / (p + ".json")
    _require(path.is_file(), "RANK1_WINDOW_MISSING")
    data = json.loads(path.read_bytes())
    s = data["payload"]
    _require(
        digest(s) == data["sha256"]
        and s["product"] == p
        and s["since"] == f"{2026 - years}-12-03"
        and s["through"] == "2026-12-02"
        and len(s["rank1"]) == 242 * years,
        "MAPPING_DRIFT",
    )
    for r in s["rank1"]:
        _require(
            datetime.fromisoformat(
                r.get("source_available_at")
                or r.get("readback_by")
                or r["source_closed_at"]
            )
            < datetime.fromisoformat(r["first_session_open"]),
            "RANK1_CLOCK",
        )
    a = {
        k: s[k]
        for k in ("product", "since", "through", "sessions", "rank1", "mapping_sha256")
    }
    a["segments"] = [
        {k: v[k] for k in ("contract", "start", "end", "through", "warmup")}
        for v in s["segments"]
    ]
    return a


def prepare(p, years):
    s = mapping(p, years)
    specs = []
    for part in s["segments"]:
        cfg = NativeConfig(
            part["contract"],
            DAY(part["warmup"]),
            DAY(part["start"]),
            DAY(part["through"]),
            D(1000000),
            D(1),
            1,
            "historical",
            signal_frequency="1m",
            strategy_id="lxj_original",
            minimum_order_size=True,
        )
        sessions = {
            d: w
            for d, w in s["sessions"].items()
            if part["warmup"] <= d <= part["through"]
        }
        try:
            packet = preflight(cfg, bundle, sessions=sessions)
            t, bounds = terms(cfg, packet)
            specs.append((cfg, packet, t, bounds))
        except Exception as exc:
            exc.lxj_contract = cfg.contract
            raise
    _require(len({c.contract for c, *_ in specs}) == len(specs), "REPEATED_CONTRACT")
    return s, specs


import gzip
from hashlib import sha256
from decimal import localcontext
from collections import Counter
from phase1_donchian_native import (
    ChannelLeg,
    ChannelRun,
    local,
    AVAILABILITY,
    raw_money,
    MONEY_POLICY,
    rollover_code_digest,
    run_engine,
    execution_tick,
    intraday_endpoints,
    BacktestError,
)
from app.backtest_center.native_signal_bars import intraday_opening_slots
from app.backtest_center.provenance import code_digest
from app.backtest_center.signed_account import fee_per_lot
from lxj_model import Model, exit_reason, group


def inputs(c, packet, bounds, until):
    model = Model(GUIDED_PRODUCTS[c.product].multiplier)
    ends = intraday_endpoints(packet.sessions, "5m")
    close = {}
    quotas = {}
    for w in packet.sessions:
        close[w.day, w.start.date() != w.day] = w.end
    for d in bounds:
        if c.product in BOUNDED:
            quotas[d] = intraday_opening_slots(
                tuple(w for w in packet.sessions if w.day == d), "15m"
            )
    data = {}
    warm = 0
    for m in packet.minutes.values():
        d = m.session.day
        if d > until:
            break
        live = d >= c.start
        ma, signals = model.step(m, m.end in ends, execution_tick(c.product, d), live)
        if not live:
            warm += 1
            continue
        data[m.end] = (ma, signals, len(model.rows), close[group(m)])
        for k in signals:
            model.stats[f"{k}.signals"] += 1
    return bounds, quotas, warm, data, model.stats


class Leg(ChannelLeg):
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
        self.limits, self.quotas, self.warmup, self.data, _ = manager.inputs[index]
        self.pending = self.exit = self.flat_at = self.previous_quote = None
        self.prev = self.today = self.position_plan = None
        self.opened = {}
        self.submissions = Counter()

    def guard(self, at):
        super().guard(at)
        for order, child, _ in self.orders.values():
            if (
                self.packet.minutes[at].volume < child["quantity"]
                and not order.is_final()
            ):
                child["candidate_guard"] = "MINUTE_CAPACITY"
                self.env.broker.cancel_order(order)

    def drive(self, m, active, rolling):
        at = m.end
        last = self.prev
        self.prev = m
        if last and active:
            self.decide(last, m, rolling)
        self.previous_quote = at + AVAILABILITY, m.close
        if active and at in self.data and at == self.data[at][-1]:
            _require(not self.witness.side, "SESSION_CLOSE_UNFILLED")

    def decide(self, last, m, rolling):
        at, d = m.end, m.session.day
        if self.today != d:
            self.today = d
            self.start_cash = self.witness.realized_cash
            self.first_trade = len(self.witness.trades)
            self.halt = self.paused = False
            self.until = at
            self.protected = 0
        if last.session.day != d or last.end not in self.data:
            return
        ma, signals, n, end = self.data[last.end]
        known = last.end + AVAILABILITY
        w = self.witness
        can_send = at + MINUTE <= m.session.end and known < at
        if w.side:
            if rolling:
                raise BacktestError("ROLLOVER_INTERRUPTED")
            if not self.exit and last.end >= datetime.fromisoformat(
                w.lots[0].entry["native_fill_at"]
            ):
                reason = exit_reason(self.position_plan, last, ma)
                if end - at <= 10 * MINUTE:
                    reason = reason or "SESSION_CLOSE"
                if reason:
                    self.exit = self.attempt(reason, last.end, known, w.side, known)
            if self.exit and can_send:
                self.exit["ready_after"] = self.exit["intent_created_at"]
                self.submit(m, self.exit, False)
            return
        if (
            rolling
            or self.halt
            or not can_send
            or last.session != m.session
            or (self.flat_at and self.flat_at > last.end)
        ):
            return
        if n == 90 and not self.protected:
            self.protected = max(0, w.realized_cash - self.start_cash)
        pnl = w.realized_cash - self.start_cash
        if (
            pnl < -self.start_cash / 100
            or self.protected
            and pnl < self.protected * D(".6")
            or sum(D(x["net_pnl"]) <= 0 for x in w.trades[self.first_trade :]) >= 3
        ):
            self.halt = True
            return
        if not self.paused and pnl < -self.start_cash / 200:
            self.paused = True
            self.until = at + 15 * MINUTE
        plan = signals.get(self.manager.params[0])
        if not plan or at < self.until or end - at <= 11 * MINUTE:
            return
        attempt = self.attempt("SIGNAL_OPEN", last.end, known, plan.side, known)
        attempt.update(
            ready_after=known.isoformat(),
            branch=plan.branch,
            stop=str(plan.stop),
            target=str(plan.target),
            reference=str(plan.reference),
        )
        slip = self.tick * self.config.slippage_ticks
        risk = (abs(plan.reference - plan.stop) + 2 * slip) * self.multiplier
        for effect, price in [("OPEN", plan.reference), ("CLOSE_TODAY", plan.stop)]:
            risk += fee_per_lot(
                self.rates[d],
                effect,
                price,
                self.multiplier,
                self.config.commission_multiplier,
            )
        if risk * self.limits[d][0] > w.realized_cash / 100:
            attempt["reason"] = "RISK_LIMIT"
            return
        self.position_plan = plan
        self.submit(m, attempt, True)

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
        if opening and d in self.quotas:
            self.submissions[d] += 1
            _require(
                self.submissions[d] <= self.quotas[d], "CANNOT_CERTIFY_DAILY_OPEN_COUNT"
            )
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
            sleeve="lxj",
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
        if self.costs.order_policy in LIMIT_POLICIES:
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


class Run(ChannelRun):
    leg_type = Leg

    def pre_settlement(self, event):
        _require(not self.positions(), "SESSION_CLOSE_UNFILLED")
        super().pre_settlement(event)
        for leg in self.legs:
            if (
                leg.ec_transition is not None
                and self.env.trading_dt.date() in leg.execution_days
            ):
                leg.ec_transition.begin_settlement(self.env.trading_dt.date())


def study(s, specs, args):
    native_code = code_digest("signed_futures")
    p = s["product"]
    dest = OUT / f"{args.years}y" / "accounts"
    dest.mkdir(exist_ok=True)
    with localcontext() as ctx:
        ctx.prec = 28
        data = [
            inputs(c, m, b, DAY(part["end"]))
            for (c, m, t, b), part in zip(specs, s["segments"])
        ]
    counts = dict(sum((x[-1] for x in data), Counter()))
    print(p, "plans", [counts.get(f"{i}.signals", 0) for i in range(1, 10)])
    for tick in args.ticks:
        for k in args.models:
            with localcontext() as ctx:
                ctx.prec = 28
                triples = [
                    (replace(c, slippage_ticks=tick, strategy_id=f"lxj_{k}"), m, t)
                    for c, m, t, b in specs
                ]
                cfg = replace(triples[0][0], end=DAY(s["through"]))
                terms = {c.contract: t for c, m, t in triples}
                snap = dict(
                    product=p,
                    start=s["since"],
                    end=s["through"],
                    input_sha256=digest(s),
                    physical_contracts=list(terms),
                    money_policy=MONEY_POLICY,
                    decision_policy="lxj_minimum_lot_first_target_v1",
                    availability_policy="completed_plus_2_seconds",
                    formula=k,
                    slippage=tick,
                    capital=str(cfg.initial_capital),
                    runner=sha256(Path(__file__).read_bytes()).hexdigest(),
                    model=sha256(
                        Path(__file__).with_name("lxj_model.py").read_bytes()
                    ).hexdigest(),
                    native_code_sha256=native_code,
                    rollover=rollover_code_digest(),
                    engine=specs[0][1].compatibility,
                    native=[
                        (c.contract, m.slice_hash, t.rows_sha256, t.artifact_sha256)
                        for c, m, t in triples
                    ],
                    counts=counts,
                    capacity_proof="15m_count" if p in BOUNDED else "1m",
                )
                uid = digest(snap)
                path = dest / f"{p}-{k}-{tick}-{uid}.gz"
                if path.exists():
                    continue
                run = Run(
                    cfg,
                    uid,
                    triples,
                    terms,
                    s["segments"],
                    s["rank1"],
                    snap,
                    lambda _: None,
                    params=(k,),
                    direction="both",
                    inputs=data,
                )
                try:
                    res = run_engine(run)
                except BacktestError as e:
                    print(
                        p,
                        k,
                        tick,
                        "INTERRUPTED",
                        e.code,
                        len(run.fills),
                        len(run.settlements),
                    )
                    if not run.started:
                        raise
                    res = dict(
                        error=e.code,
                        fills=run.fills,
                        settlements=run.settlements,
                        attempts=[a for l in run.legs for a in l.attempts],
                    )
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(
                    gzip.compress(
                        encode(
                            dict(run_id=uid, snapshot=snap, result=res, sha=digest(res))
                        ).encode(),
                        compresslevel=2,
                        mtime=0,
                    )
                )
                tmp.replace(path)
                print(p, k, tick, uid[:10], len(run.fills), len(run.settlements))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--years", type=int, choices=[1, 3], default=1)
    parser.add_argument(
        "--models",
        type=int,
        nargs="+",
        choices=range(1, 10),
        default=list(range(1, 10)),
    )
    parser.add_argument("--ticks", type=int, nargs="+", choices=[1, 2], default=[1, 2])
    parser.add_argument("products", nargs="*")
    args = parser.parse_args()
    scope = sorted(set(load_operational_products()) - CFFEX_INDEX_PRODUCTS)
    _require(len(scope) == 41 and set(args.products) <= set(scope), "SCOPE_DRIFT")
    with bundle_access(bundle):
        for p in args.products or scope:
            try:
                s, specs = prepare(p, args.years)
                print(
                    p,
                    "OK",
                    len(specs),
                    sorted({v[0] for *_, b in specs for v in b.values()}),
                )
                if not args.check:
                    study(s, specs, args)
                del specs
            except Exception as e:
                import traceback

                print(
                    p,
                    "BLOCK",
                    getattr(e, "lxj_contract", "-"),
                    getattr(e, "code", type(e).__name__),
                    [
                        (Path(x.filename).name, x.lineno)
                        for x in traceback.extract_tb(e.__traceback__)[-4:]
                    ],
                )


if __name__ == "__main__":
    main()

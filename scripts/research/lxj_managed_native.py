"""Run matched size control and book management on the original Plus inputs."""

import argparse
from collections import Counter
from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D, localcontext
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig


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
from app.backtest_center.provenance import code_digest
from app.backtest_center.signed_account import fee_per_lot
from lxj_management import Management, Context, initial_size
from lxj_model import group, exit_reason
from lxj_native import (
    Leg,
    Run,
    MINUTE,
    local,
    raw_money,
    ao_delivery,
    LIMIT_POLICIES,
    ROOT,
    OUT,
    DAY,
    archive,
    prepare,
    GUIDED_PRODUCTS,
    CFFEX_INDEX_PRODUCTS,
    load_operational_products,
    bundle_access,
    bundle,
    _require,
    BacktestError,
    run_engine,
    rollover_code_digest,
    AVAILABILITY,
    MONEY_POLICY,
    intraday_endpoints,
    execution_tick,
    BOUNDED,
    intraday_opening_slots,
)

DEST = ROOT / "output/lxj-managed/1y"


def order_bounds(t, bounds):
    if t.order_policy != archive.HISTORICAL_LIMIT_POLICY:
        return bounds
    raw = t.path.read_bytes()
    _require(
        sha256(raw).hexdigest() == (t.order_terms_sha256 or t.artifact_sha256),
        "ORDER_EVIDENCE_DRIFT",
    )
    facts = json.loads(raw)["evidence"]["historical_limit_order_quantity"]
    _require(
        facts["contracts"] == [t.contract] and facts["minimum_per_order"] == 1,
        "ORDER_IDENTITY",
    )
    # The original one-lot protocol deliberately capped size at one.
    # Use the actual pinned per-ticket maximum and the dated gross cap, separately.
    return {
        d: (
            1,
            1,
            facts["maximum_per_order"],
            int(D(t.rows[d]["max_order_quantity"]))
            if t.rows[d]["max_order_quantity"] is not None
            else None,
        )
        for d in bounds
    }


def inputs(c, packet, bounds, until):
    model = Context(GUIDED_PRODUCTS[c.product].multiplier)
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
    model.seconds = {}
    extra = {}
    data = {}
    warm = 0
    for m in packet.minutes.values():
        d = m.session.day
        if d > until:
            break
        live = d >= c.start
        prev = model.last
        volume = D(sum(model.vol)) / 20
        ma, signals = model.step(m, m.end in ends, execution_tick(c.product, d), live)
        if not live:
            warm += 1
            continue
        extra[m.end] = (
            prev,
            volume,
            max(2 * model.tick, D("0.15") * sum(model.ranges) / 14),
        )
        data[m.end] = (ma, signals, len(model.rows), close[group(m)])
        for k in signals:
            model.stats[f"{k}.signals"] += 1
    return bounds, quotas, warm, data, model.stats, model.seconds, extra


class ManagedLeg(Leg):
    def __init__(self, manager, index, config, packet, costs, through):
        raw = manager.inputs[index]
        manager.inputs[index] = raw[:5]
        try:
            super().__init__(manager, index, config, packet, costs, through)
        finally:
            manager.inputs[index] = raw
        self.seconds, self.extra = raw[5:]
        self.mode = manager.params[1]
        self.current = None
        self.losses = 0
        self.blocked = Counter()

    def guard(self, at):
        super().guard(at)
        for order, child, a in self.orders.values():
            if a["role"].startswith("ADD_") and not order.is_final():
                if (D(child["modeled_price"]) - D(a["basis"])) * a["side"] <= 0:
                    child["candidate_guard"] = "NOT_FAVORABLE"
                    self.env.broker.cancel_order(order)

    def decide(self, last, m, rolling):
        at, d = m.end, m.session.day
        w = self.witness
        if self.today != d:
            self.today = d
            self.start_cash = w.realized_cash
            self.halt = self.paused = False
            self.until = at
            self.losses = self.protected = 0
        if last.session.day != d or last.end not in self.data:
            return
        ma, signals, n, end = self.data[last.end]
        known = last.end + AVAILABILITY
        can_send = at + MINUTE <= m.session.end and known < at
        if w.side:
            _require(not rolling, "ROLLOVER_INTERRUPTED")
            if last.end < self.last_fill:
                return
            plan = self.current.plan
            cutoff = end - at <= 10 * MINUTE
            if self.mode == "control":
                reason = exit_reason(plan, last, ma) or (
                    "SESSION_CLOSE" if cutoff else None
                )
                decision = (reason, w.quantity()) if reason else None
            else:
                decision = self.current.action(
                    last,
                    ma,
                    *self.extra[last.end],
                    w.quantity(),
                    w.average,
                    self.limits[d][1],
                    cutoff,
                    can_send and last.session == m.session and end - at > 11 * MINUTE,
                )
            if decision:
                role, q = decision
                if role.startswith("ADD_"):
                    if self.exit:
                        return
                    lo, cl, hi, cap = self.limits[d]
                    # Do not round a sub-minimum addition up, or average down on a gap.
                    if (
                        q < lo
                        or q + w.quantity() > hi
                        or (last.close - w.average) * w.side <= 0
                        or (cap is not None and self.opened.get(d, 0) + q > cap)
                    ):
                        self.blocked["ADD_SIZE_OR_PRICE"] += 1
                        return
                    cost = self.unit_cash(d, last.close, w.side)
                    if (
                        cost * q > D(str(self.manager.account.cash))
                        or self.unit_risk(d, last.close, w.average) * q
                        > self.cycle_cash / 100
                    ):
                        self.blocked["ADD_RISK"] += 1
                        return
                    a = self.attempt(role, last.end, known, w.side, known)
                    a.update(
                        ready_after=known.isoformat(),
                        requested=q,
                        basis=str(w.average),
                        before=w.quantity(),
                    )
                    self.submit(m, a, True)
                    return
                if not self.exit or (
                    self.exit["role"] in ("FIRST", "SECOND")
                    and role not in ("FIRST", "SECOND")
                ):
                    self.exit = self.attempt(role, last.end, known, w.side, known)
                    self.exit.update(
                        ready_after=known.isoformat(),
                        requested=q,
                        before=w.quantity(),
                        basis=str(w.average),
                    )
            if self.exit and can_send:
                self.submit(m, self.exit, False)
            return
        if (
            rolling
            or self.halt
            or not can_send
            or last.session != m.session
            or self.flat_at
            and self.flat_at > last.end
        ):
            return
        pnl = w.realized_cash - self.start_cash
        if n == 90 and not self.protected:
            self.protected = max(0, pnl)
        if (
            pnl < -self.start_cash / 100
            or self.protected
            and pnl < self.protected * D(".6")
            or self.losses >= 3
        ):
            self.halt = True
            return
        if not self.paused and pnl < -self.start_cash / 200:
            self.paused = True
            self.until = at + 15 * MINUTE
        k = self.manager.params[0]
        plan = signals.get(k)
        if not plan or at < self.until or end - at <= 11 * MINUTE:
            return
        q = initial_size(
            self.unit_risk(d, plan.reference, plan.stop),
            self.unit_cash(d, plan.reference, plan.side),
            w.realized_cash,
            D(str(self.manager.account.cash)),
            self.limits[d],
            self.opened.get(d, 0),
        )
        if not q:
            self.blocked["SIZE"] += 1
            return
        self.current = Management(plan, q, self.seconds[last.end, k])
        self.cycle_cash = w.realized_cash
        a = self.attempt("SIGNAL_OPEN", last.end, known, plan.side, known)
        a.update(
            ready_after=known.isoformat(),
            requested=q,
            branch=plan.branch,
            stop=str(plan.stop),
            target=str(plan.target),
            reference=str(plan.reference),
            second=str(self.current.second)
            if self.current.second is not None
            else None,
        )
        self.submit(m, a, True)

    def unit_risk(self, d, ref, stop):
        risk = (
            abs(ref - stop) + 2 * self.tick * self.config.slippage_ticks
        ) * self.multiplier
        for effect, price in [("OPEN", ref), ("CLOSE_TODAY", stop)]:
            risk += fee_per_lot(
                self.rates[d],
                effect,
                price,
                self.multiplier,
                self.config.commission_multiplier,
            )
        return risk

    def submit(self, minute, attempt, opening):
        from rqalpha import api

        at, d, side = minute.end, minute.session.day, attempt["side"]
        qtime, ref = self.previous_quote
        _require(
            qtime < at
            and (
                (not self.witness.quantity())
                if attempt["role"] == "SIGNAL_OPEN"
                else self.witness.side == side
            ),
            "ORDER_STATE",
        )
        lo, cl, hi, cap = self.limits[d]
        qty = attempt["requested"]
        _require(opening or qty <= self.witness.quantity(), "CLOSE_SIZE")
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


class ManagedRun(Run):
    leg_type = ManagedLeg

    def fill(self, event):
        leg = self.legs[self.active]
        _, child, a = leg.orders[event.trade.order_id]
        super().fill(event)
        _require(child["filled"] == child["quantity"], "PARTIAL_NATIVE_EXECUTION")
        leg.last_fill = datetime.fromisoformat(leg.fills[-1]["native_fill_at"])
        w = leg.witness
        leg.exit = None
        leg.current.filled(a["role"])
        if (
            a["role"] == "FIRST"
            and w.side
            and (D(leg.fills[-1]["price"]) - w.average) * w.side <= 0
        ):
            # A delayed loss cannot enable a new addition.
            leg.current.tests = 2
        if not w.side:
            leg.losses += int(w.realized_cash <= leg.cycle_cash)
            leg.current = None

    def result(self, native):
        result = super().result(native)
        result["report"]["skips"] = dict(sum((l.blocked for l in self.legs), Counter()))
        return result


def study(s, specs, args):
    native_code = code_digest("signed_futures")
    p = s["product"]
    dest = DEST / "accounts"
    dest.mkdir(exist_ok=True, parents=True)
    with localcontext() as ctx:
        ctx.prec = 28
        data = [
            inputs(c, m, order_bounds(t, b), DAY(part["end"]))
            for (c, m, t, b), part in zip(specs, s["segments"])
        ]
    counts = dict(sum((x[4] for x in data), Counter()))
    print(p, "plans", [counts.get(f"{i}.signals", 0) for i in range(1, 10)])
    source = json.loads(
        gzip.decompress((OUT / "1y" / "signals" / f"{p}.gz").read_bytes())
    )
    src = source["data"]
    _require(
        source["sha"] == digest(src)
        and src["input_sha256"] == digest(s)
        and not src["errors"]
        and src["native"] == [[c.contract, m.slice_hash] for c, m, _, _ in specs]
        and counts == src["stats"]
        and src["model"]
        == sha256(Path(__file__).with_name("lxj_model.py").read_bytes()).hexdigest(),
        "SOURCE_DRIFT",
    )
    lookup = {(k, c, at): v for k, c, d, at, *v in src["plans"]}
    for (c, _, _, _), item in zip(specs, data):
        for at, (_, signals, _, _) in item[3].items():
            for k, plan in signals.items():
                _require(
                    lookup.pop((k, c.contract, at.isoformat()), None)
                    == [
                        plan.side,
                        plan.branch,
                        str(plan.reference),
                        str(plan.stop),
                        str(plan.target),
                    ],
                    "ENTRY_DRIFT",
                )
    _require(not lookup, "PLAN_COVERAGE")
    for mode in ["control", "managed"]:
        for tick in args.ticks:
            for k in args.models:
                with localcontext() as ctx:
                    ctx.prec = 28
                    triples = [
                        (
                            replace(
                                c, slippage_ticks=tick, strategy_id=f"lxj_{mode}_{k}"
                            ),
                            m,
                            t,
                        )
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
                        decision_policy=f"lxj_size10_{mode}_v1",
                        mode=mode,
                        source=source["sha"],
                        original=sha256(
                            Path(__file__).with_name("lxj_native.py").read_bytes()
                        ).hexdigest(),
                        policy=sha256(
                            Path(__file__).with_name("lxj_management.py").read_bytes()
                        ).hexdigest(),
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
                    path = dest / f"{p}-{k}-{tick}-{mode}-{uid}.gz"
                    if path.exists():
                        continue
                    run = ManagedRun(
                        cfg,
                        uid,
                        triples,
                        terms,
                        s["segments"],
                        s["rank1"],
                        snap,
                        lambda _: None,
                        params=(k, mode),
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
                        if not run.started or e.code not in (
                            "SESSION_CLOSE_UNFILLED",
                            "CANNOT_CERTIFY_DAILY_OPEN_COUNT",
                        ):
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
                                dict(
                                    run_id=uid,
                                    snapshot=snap,
                                    result=res,
                                    sha=digest(res),
                                )
                            ).encode(),
                            compresslevel=2,
                            mtime=0,
                        )
                    )
                    tmp.replace(path)
                    print(
                        p, k, tick, mode, uid[:10], len(run.fills), len(run.settlements)
                    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--years", type=int, choices=[1], default=1)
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

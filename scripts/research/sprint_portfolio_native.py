"""Historical experiment; one native futures account, two independent strategy sleeves."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D, localcontext
from pathlib import Path
import os
import shutil
import traceback
import json

from sprint_portfolio import OUT, BUNDLE
import htdy_portfolio_native as ht
from scripts.research import subing_jm_v257 as jm
from app.backtest_center.plus_inputs import preflight
from app.backtest_center.rollover_trial import _require
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center import subing_jm_native as native
from app.backtest_center.codec import digest, encode
from app.backtest_center.errors import BacktestError
from app.backtest_center.execution_ticks import execution_tick
from scripts.research import (
    subing_original_replay89 as ref,
    subing_original_quarter89 as quarter,
)
import gc
import gzip
import sys

WINDOW = ("2023-12-04", "2026-03-31")
DAYS = 561
HT = Path(os.environ["SPRINT_HT"])
JM = Path(os.environ["SPRINT_JM"])


def copy_verified(src, dest):
    _require(
        src == src.resolve() and dest == dest.resolve() and src.is_file(), "BUNDLE_PATH"
    )
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(f".tmp{os.getpid()}")
        with tmp.open("xb") as stream, src.open("rb") as original:
            shutil.copyfileobj(original, stream)
        tmp.replace(dest)
    _require(ht.hashfile(dest) == ht.hashfile(src), "BUNDLE_MISMATCH")


def prepare():
    _require(OUT.resolve() == OUT, "OUTPUT_PATH")
    OUT.mkdir(parents=True, exist_ok=True)
    with bundle_access(JM), bundle_access(HT), bundle_access(BUNDLE, exclusive=True):
        specs, _, _, _, _ = jm.inputs(JM)
        for path in HT.iterdir():
            if path.is_file():
                copy_verified(path, BUNDLE / path.name)
        for product in ht.PRODUCTS:
            s = json.loads((ht.INPUT / "60m" / (product + ".json")).read_bytes())[
                "payload"
            ]
            for segment in s["segments"]:
                key = Path("h5/future") / (segment["contract"] + ".h5")
                copy_verified(HT / key, BUNDLE / key)
        for cfg, packet, costs in specs:
            key = Path("h5/future") / (cfg.contract + ".h5")
            copy_verified(JM / key, BUNDLE / key)
            rebased = preflight(cfg, BUNDLE)
            _require(
                packet.minutes == rebased.minutes
                and packet.days == rebased.days
                and packet.sessions == rebased.sessions,
                "JM_INPUT_CONFLICT",
            )
            print("verified", cfg.contract, len(packet.minutes))
        print("BUNDLE_READY")


def main(args):
    try:
        if args == ["--prepare"]:
            prepare()
        else:
            batch(args)
    except Exception as exc:
        print(
            "BLOCKED",
            type(exc).__name__,
            getattr(exc, "code", ""),
            [
                (Path(f.filename).name, f.lineno)
                for f in traceback.extract_tb(exc.__traceback__)[-7:]
            ],
        )
        raise SystemExit(1)


class JMLeg(native.SubingLeg):
    flat_at = None

    def __init__(self, *args):
        super().__init__(*args)
        self.execution_days = ht.execution_calendar(self.config, self.packet)
        self.engine_start = self.execution_days[0]
        self.visited = iter(
            m.end
            for m in self.packet.minutes.values()
            if m.session.day >= self.engine_start
        )
        _require(
            all(execution_tick("jm", d) == self.tick for d in self.execution_days),
            "TICK_DRIFT",
        )

    def opening_quantity(self, day, attempt):
        return attempt["requested"]

    def submit_native(self, minute, attempt, qty, side, effect):
        if effect != "OPEN" and attempt["orders"]:
            last = attempt["orders"][-1]
            failed = datetime.fromisoformat(last["candidate_bar_end"])
            _require(
                last["position_effect"] != "OPEN"
                and last["filled"] == 0
                and failed <= minute.end,
                "JM_EXIT_RETRY_UNBOUND",
            )
            ready = failed + ht.AVAILABILITY
            if not ht.can_submit(minute.end, ready):
                return
            attempt["ready_after"] = ready.isoformat()
        # Reserve the same-clock orders in the native portfolio's canonical order.
        attempt.update(requested=qty, side=1 if side == "LONG" else -1, effect=effect)
        quote = (
            datetime.fromisoformat(attempt["signal_bar_end"]),
            D(attempt["order_reference_price"]),
        )
        _require(quote[0] < minute.end, "JM_QUOTE_AFTER_SUBMISSION")
        self.manager.parent.queue.append(
            (effect == "OPEN", "jm", self, minute, attempt, quote)
        )

    def dispatch(self, minute, attempt, opening, quote):
        side = "LONG" if attempt["side"] == 1 else "SHORT"
        super().submit_native(
            minute, attempt, attempt["requested"], side, attempt["effect"]
        )

    def guard(self, at):
        super().guard(at)
        for order, child, _ in self.orders.values():
            if child.get("candidate_guard"):
                continue
            m = self.packet.minutes[at]
            if m.volume < child["quantity"]:
                child["candidate_guard"] = "INSUFFICIENT_VOLUME_FOR_FULL_ORDER"
            elif child["position_effect"] == "OPEN":
                b = self.manager.policy.book
                request = b.pending_opens[self.contract]
                rates = self.rates[m.session.day]
                rate = rates["margin" if request.side == "LONG" else "short_margin"]
                fee = native.fee_per_lot(
                    rates,
                    "OPEN",
                    m.open,
                    self.multiplier,
                    self.config.commission_multiplier,
                )
                cost = (fee + self.execution_cost_per_lot()) * request.quantity
                if (
                    request.quantity * self.multiplier * m.open * rate
                    > (b.cash - cost) * b.policy.margin_fraction
                ):
                    child["candidate_guard"] = "P7_MARGIN"
            if child.get("candidate_guard") and not order.is_final():
                self.env.broker.cancel_order(order)

    def execution_cost_per_lot(self):
        return ht.slippage_cost(
            self.manager.parent.snapshot["slip"], self.tick, self.multiplier, 1
        )

    def record_native_fill(self, event):
        return super().record_native_fill(
            event, execution_cost_per_lot=self.execution_cost_per_lot()
        )

    def cancel_entry(self, at, reason):
        super().cancel_entry(at, self.pending.get("reason", reason))

    def expire_failed_exit(self):
        # JM obligations survive session boundaries under the original V5 contract.
        _require(not self.orders, "JM_PENDING_NATIVE")


class JMSleeve(native.SubingRun):
    leg_type = JMLeg

    def positions(self):
        return {k: v for k, v in self.parent.positions().items() if k in self.terms}


class Portfolio(ht.Shared):
    expected_days = DAYS

    def __init__(self, books, snap, stream):
        self.lead_product = next(iter(books))
        super().__init__(books, snap, stream)

    def handle_bar(self, ctx, bars):
        try:
            super().handle_bar(ctx, bars)
        except BacktestError as exc:
            # Plus tears down its environment before run_engine propagates the error.
            if exc.code == "CASH_OR_MARGIN":
                self.failed_balance = {
                    field: str(ht.money(D(str(getattr(self.account, field)))))
                    for field in ("total_value", "cash", "margin", "frozen_cash")
                }
            raise

    def post_settlement(self, event):
        super().post_settlement(event)
        if "jm" in self.books:
            b = self.books["jm"]
            # V5 internal day-loss gate uses its own strategy contribution. Plus cash,
            # open margin, order reservations and combined settlement stay shared.
            previous = b.equity[-1]["equity"] if b.equity else self.capital
            b.equity.append({"equity": previous + self.daily[-1]["changes"]["jm"]})

    def result(self, native):
        result = super().result(native)
        if "jm" in self.books:
            b = self.books["jm"]
            _require(
                len(b.applications) == len(b.schedule)
                and len(b.policy.book.fills) == len(b.fills),
                "JM_INCOMPLETE",
            )
            result["jm_applications"] = b.applications
        return result


def jmpolicy(q, signals, tick):
    policy = ref.base.Replay(q, ref.chain.PROBE, tick, signals)
    ref.manager.install(policy)
    quarter.install(policy)
    del policy.minutes
    return policy


def common_jm():
    with bundle_access(JM):
        specs, _, segments, rank, identity = jm.inputs(JM)
        q, signals, minutes = jm.prepare(specs, rank)
        events, _ = jm.schedule(jmpolicy(q, signals, 1), specs, "V5")
    rank = [r for r in rank if WINDOW[0] <= r["trading_day"] <= WINDOW[1]]
    _require(len(rank) == DAYS, "JM_DAYS")
    legs, parts = [], []
    for (cfg, packet, costs), segment in zip(specs, segments, strict=True):
        if segment["end"] < WINDOW[0]:
            continue
        rebased = preflight(cfg, BUNDLE)
        _require(
            packet.minutes == rebased.minutes
            and packet.days == rebased.days
            and packet.sessions == rebased.sessions,
            "JM_INPUT_CONFLICT",
        )
        start = max(WINDOW[0], segment["start"])
        cfg = replace(
            cfg,
            start=date.fromisoformat(start),
            slippage_ticks=0,
            strategy_id="subing_jm15_V5",
        )
        legs.append((cfg, rebased, costs))
        parts.append(dict(segment, start=start))
    events = {
        t: e
        for t, e in events.items()
        if WINDOW[0]
        <= str(minutes[e["contract"], t].execution.bar.trading_day)
        <= WINDOW[1]
    }
    source = dict(
        identity,
        events=list(events.values()),
        signals=jm.SIGNALS,
        v2=jm.V2,
        slices=[packet.slice_hash for _, packet, _ in legs],
    )
    print("JM ready", len(events), len(parts))
    return q, signals, minutes, events, parts, rank, legs, source


def common_ht(p):
    s, pin, specs = ht.prepare(p, "60m", D(200000))
    slices = [
        [cfg.contract, packet.slice_hash, f.rows_sha256, f.artifact_sha256]
        for cfg, packet, f in specs
    ]
    packet = specs[0][1]
    _require(
        ht.PINS[p + ".60m"]
        == digest(
            [
                pin,
                slices,
                packet.dataset_revision,
                packet.compatibility,
                ht.rollover_code_digest(),
            ]
        ),
        "HTDY_DRIFT",
    )
    end = date.fromisoformat(WINDOW[1])
    legs, parts = [], []
    for (cfg, packet, costs), part in zip(specs, s["segments"], strict=True):
        if cfg.start > end:
            continue
        if cfg.end > end:
            cfg = replace(cfg, end=end)
            packet = replace(
                packet,
                minutes={
                    k: m for k, m in packet.minutes.items() if m.session.day <= end
                },
                days={d: m for d, m in packet.days.items() if d <= end},
                sessions=tuple(w for w in packet.sessions if w.day <= end),
            )
            costs = ht.terms(cfg, packet)
        ht.limits(cfg, packet, costs)
        legs.append((replace(cfg, slippage_ticks=0), packet, costs))
        parts.append(dict(part, end=min(part["end"], WINDOW[1])))
    rank = [r for r in s["rank1"] if WINDOW[0] <= r["trading_day"] <= WINDOW[1]]
    _require(len(rank) == DAYS, "HT_DAYS")
    print("HT ready", p, len(legs))
    return s, legs, parts, rank


def book(capital, specs, parts, rank, snap, uid, cls, **kwargs):
    legs = [
        (replace(c, initial_capital=D(capital)), packet, costs)
        for c, packet, costs in specs
    ]
    config = replace(legs[0][0], end=legs[-1][0].end)
    return cls(
        config,
        uid,
        legs,
        {c.contract: f for c, _, f in legs},
        parts,
        rank,
        snap,
        lambda _: None,
        **kwargs,
    )


def execute(label, capital, tick, h, j, source):
    q, signals, minutes, events, parts, rank, legs, identity = j
    inputs = dict(jm=identity, ht={p: ht.PINS[p + ".60m"] for p in h})
    snap = dict(
        policy="htdy_A_jm_V5_independent_cost_v2",
        window=WINDOW,
        profile=label,
        capital=capital,
        slip=tick,
        max_margin="0.3" if label == "risk" else "1",
        max_positions=7,
        max_lots=100,
        risk_policy="none",
        delay=2,
        source=source,
        inputs=inputs,
        input_sha256=digest(inputs),
    )
    uid = digest(snap)
    path = OUT / f"{label}-{capital}-{tick}-{uid}.json.gz"
    stream = OUT / f"{uid}.minutes.gz"
    _require(path.resolve() == path and stream.resolve() == stream, "RESULT_PATH")
    blocked = OUT / (uid + ".blocked.json")
    incomplete = OUT / (uid + ".incomplete.minutes.gz")
    _require(
        blocked.resolve() == blocked
        and incomplete.resolve() == incomplete
        and not (blocked.exists() and path.exists()),
        "AMBIGUOUS_ACCOUNT",
    )
    if blocked.exists():
        failure = json.loads(blocked.read_bytes())
        signature = failure.pop("sha")
        _require(
            signature == digest(failure)
            and failure["run_id"] == digest(failure["snapshot"]) == uid
            and failure["reason"] == "CASH_OR_MARGIN"
            and failure["minute_sha"] == ht.hashfile(incomplete),
            "BLOCKED_DRIFT",
        )
        print("verified blocked", uid)
        return
    if path.exists():
        with gzip.open(path) as f:
            old = json.load(f)
        _require(
            uid == old["run_id"] == digest(old["snapshot"])
            and digest(old["result"]) == old["sha"]
            and ht.hashfile(stream) == old["result"]["minute_sha"],
            "ARCHIVE_CHANGED",
        )
        print("verified existing", uid)
        return
    books = {}
    if label != "jm":
        for p, (s, specs, segments, proof) in h.items():
            books[p] = book(
                capital,
                specs,
                segments,
                proof,
                snap,
                uid,
                ht.Sleeve,
                inputs=s,
                direction="both",
                params=(),
            )
    if label != "ht":
        b = books["jm"] = book(capital, legs, parts, rank, snap, uid, JMSleeve)
        policy = jmpolicy(q, signals, tick)
        policy.book = native.DecisionState(
            uid,
            replace(policy.book.policy, initial_cash=D(capital)),
            calendar=policy.book.calendar,
        )
        b.policy, b.schedule, b.minutes, b.applications = policy, events, minutes, []
    print("START", label, capital, tick, uid)
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    try:
        with gzip.open(tmp, "xt", compresslevel=1) as out:
            run = Portfolio(books, snap, out)
            result = ht.run_engine(run)
    except BacktestError as exc:
        if exc.code != "CASH_OR_MARGIN":
            raise
        failure = dict(
            snapshot=snap,
            run_id=uid,
            reason=exc.code,
            at=run.last_min.isoformat(),
            min_cash=str(run.cash_min),
            steps=run.steps,
            minute_sha=ht.hashfile(tmp),
            account=run.failed_balance,
            latest=run.fills[-1] if run.fills else None,
        )
        failure["sha"] = digest(failure)
        tmp.replace(incomplete)
        with tmp.open("x") as f:
            f.write(encode(failure))
        tmp.replace(blocked)
        print("BLOCKED", label, capital, tick, exc.code, failure["at"])
        return
    tmp.replace(stream)
    result["minute_sha"] = ht.hashfile(stream)
    result = json.loads(json.dumps(result, default=str, allow_nan=False))
    with gzip.open(tmp, "xt", compresslevel=2) as f:
        f.write(
            encode(dict(run_id=uid, snapshot=snap, result=result, sha=digest(result)))
        )
    tmp.replace(path)
    print(
        "DONE", label, capital, tick, len(run.fills), run.daily[-1]["after"]["equity"]
    )


def batch(args):
    with bundle_access(BUNDLE, exclusive=True), localcontext(ht.MONEY_CONTEXT):
        j = common_jm()
        h = {p: common_ht(p) for p in ht.PRODUCTS}
        source = {
            k: ht.hashfile(Path(m.__file__))
            for k, m in list(sys.modules.items())
            if k.startswith(
                (
                    "scripts.research.subing_",
                    "scripts.research.phase1_",
                    "guiyi_quant.subing_",
                    "guiyi_quant.newow.trend_band",
                    "htdy_portfolio",
                    "guiyi_quant.htdy_paper.execution",
                    "phase1_",
                    "app.backtest_center.",
                    "sprint_portfolio",
                )
            )
            and getattr(m, "__file__", None)
        }
        _require(set(args) <= {"ht", "jm", "both", "risk"}, "INVALID_GROUP")
        capitals = (200000, 1000000, 100000, 500000)
        for capital in capitals:
            for tick in (1, 2):
                for label in ("jm", "ht", "both", "risk"):
                    if args and label not in args:
                        continue
                    with localcontext(ht.MONEY_CONTEXT):
                        execute(label, capital, tick, h, j, source)
                    gc.collect()

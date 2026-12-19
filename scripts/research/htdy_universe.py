"""Re-evaluate the audited 43-product HTDY H1 archive in isolated Plus accounts.

Use scripts/run_research.py. New accounts keep the original 1M CNY basis,
completed 32-bar endpoint decisions and the reviewed order rules. Only execution
moves to HTDY independent slippage and the delayed retry contract.
"""

from __future__ import annotations

import csv
import fcntl
import gc
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import sysconfig
import traceback
import types
from dataclasses import replace
from decimal import Decimal as D, localcontext
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "scripts/research"
SOURCE = ROOT / "output/htdy60-43-3y-20261215"
OUT = ROOT / "output/sprint43/htdy"
BASE = "89954ac38e3dc9bdff3d810ea373fb8b0bfef356"
CHANNEL_BASE = "713e73bb76b9e1837eeb864c00050a6e1f0c74aa"
CHANNEL_SHA = "fe6cdcb1c7720e554cbf5d4b91124881b5fce6a61f54de81a588937d37676b1f"
NATIVE_SHA = "d68619d4e591bc72e8b01bc8439c56fc8bfbf899f3561b53c3686d79e9cf7565"
EXECUTION = ROOT / "packages/quant-core/guiyi_quant/htdy_paper/execution.py"
EXECUTION_SHA = "16a81b235b35e9745192d4ba6b458befe8f0c08a32d5f92203cf3449bed38877"
ARCHIVE_SHA = "313ae8ee9a55e23641a5ba3cc321d4514c7907509ca1decce346043c7b569787"
SI_SHA = "0bfe5ec1fcc8b2015d8c90ce18ca3be1786848cd555118a3892cbf69e98f91d8"
INDEX_SHA = "b737433697db459108b3f8012491ec0ee327da691ad08f9abc96cc0b6808e4ff"
GAPS_SHA = "e0ed6d8f463e2d2dbb7a9c1a32f3cf34fcb1544160db021c4aa764242ffe1a2c"
MINUTE_PIN = "b26ddb3d8b236f787dbedc2bb93c878f416b4892f97ee8102ddd62f032eb6132"
BUNDLE_PIN = "1ccc2cd78667d8dba16ee128f147197279e9a7686622b0d6256aa1460afc7ef3"
FIELDS = "product,ticks,status,reason,run_id,artifact,start,end,capital,net_pnl,max_drawdown_pct,closed,open,commission,slippage,sha256".split(
    ","
)


def check(value, code):
    if not value:
        raise ValueError(code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path, pin=None):
    check(path.resolve() == path and path.is_file(), "ARCHIVE_MISSING")
    raw = path.read_bytes()
    check(pin is None or sha(raw) == pin, "ARCHIVE_CHANGED")
    return raw


def load_module(path, raw, pin):
    check(sha(raw) == pin, "ADAPTER_DRIFT")
    mod = types.ModuleType(path.stem)
    mod.__file__ = str(path)
    if pin in (ARCHIVE_SHA, SI_SHA):
        # These two immutable research adapters predate the witness rename.
        # Disallow their original missing-cost extraction and native bootstrap.
        raw = raw.replace(
            b"from app.backtest_center.bd_account import BDWitness",
            b"from app.backtest_center.signed_account import SignedWitness as BDWitness",
        )
        raw = (
            raw[: raw.index(b"  path.parent.mkdir")]
            + b"  _require(path.is_file() and path.resolve()==path, 'COST_MISSING')\n"
            + raw[raw.index(b"  x=archive.DatedCosts.load") :]
        )
        raw = (
            raw[: raw.index(b"spec=importlib.util.spec_from_file_location")]
            + b"archive=sys.modules['app.backtest_center.htdy_archive']\n"
            + raw[raw.index(b"bundle=Path(os.environ") :]
        )
        raw = raw[: raw.index(b"def execute(")]
        raw = (
            raw[: raw.index(b"if '--native' not in sys.argv:")]
            + raw[raw.index(b"sys.path.append(os.environ") :]
        )
    exec(compile(raw, str(path), "exec"), mod.__dict__)
    return mod


def scope():
    products = read(ROOT / "data/universe/active_products.txt").decode().split()
    index = read(SOURCE / "逐次回测.csv", INDEX_SHA).decode("utf-8-sig")
    records = {
        (r["代码"].lower(), int(r["每边滑点"])): r
        for r in csv.DictReader(io.StringIO(index))
    }
    gaps = json.loads(read(SOURCE / "missing.json", GAPS_SHA))
    check(
        len(products) == len(set(products)) == 43
        and set(gaps) < set(products)
        and set(records) == {(p, t) for p in products if p not in gaps for t in (1, 2)},
        "SCOPE_CHANGED",
    )
    return products, records, gaps


def summary(result, ticks):
    # Plus imports stock modules that reset the ambient precision to 10.
    from app.backtest_center.plus_reconcile import MONEY_CONTEXT

    with localcontext(MONEY_CONTEXT):
        return _summary(result, ticks)


def _summary(result, ticks):
    equity, trades, report = result["equity"], result["trades"], result["report"]
    dates = [r["trading_day"] for r in equity]
    check(
        len(dates) == 726
        and dates == sorted(set(dates)) == report["evaluation_trading_days"]
        and dates[0] == "2023-12-04"
        and dates[-1] == "2026-12-02"
        and len(report["native_settlements"]) == len(dates),
        "DAY_SET",
    )
    from datetime import date
    from app.backtest_center.execution_ticks import execution_tick
    from app.backtest_center.native_products import GUIDED_PRODUCTS
    from guiyi_quant.htdy_paper.execution import slippage_cost

    capital = D(report["evaluation_initial_equity"])
    peak, dd = capital, D(0)
    for row in equity:
        value = D(row["equity"])
        peak = max(value, peak)
        dd = max(dd, (peak - value) / peak)
    net = value - capital
    check(
        capital == 1000000
        and all(t["status"] in ("CLOSED", "OPEN") for t in trades)
        and net
        == sum(
            D(r["net_pnl"])
            if r["status"] == "CLOSED"
            else D(r["unrealized_pnl"]) - D(r["fees"])
            for r in trades
        ),
        "PNL_MISMATCH",
    )
    fees = cost = D(0)
    for f in report["native_fills"]:
        product = f["contract"][:-4].lower()
        tick = execution_tick(product, date.fromisoformat(f["trading_day"]))
        expected = slippage_cost(
            ticks, tick, GUIDED_PRODUCTS[product].multiplier, f["quantity"]
        )
        check(
            D(f["fee"]) == D(f["commission"]) + D(f["execution_cost"])
            and D(f["execution_cost"]) == expected > 0
            and D(f["price"]) == D(f["reference_open"]),
            "INDEPENDENT_COST",
        )
        fees += D(f["commission"])
        cost += D(f["execution_cost"])
    closed = sum(t["status"] == "CLOSED" for t in trades)
    check(len(trades) - closed == int(bool(report["terminal_position"])), "TRADE_COUNT")
    return dict(
        start=dates[0],
        end=dates[-1],
        capital=capital,
        net_pnl=net,
        max_drawdown_pct=round(dd * 100, 6),
        closed=closed,
        open=len(trades) - closed,
        commission=fees,
        slippage=cost,
    )


def account(adapter, v3):
    # Reuse v3 submission timing, pre-fill guards and native transaction costs.
    # Only the historical adapter knows the full universe's exchange-specific
    # order types, repeated SI segments, AO delivery and EC transition rules.
    class PhysicalLeg(v3.Leg, adapter.Leg):
        __init__ = adapter.Leg.__init__
        drive = adapter.Leg.drive

        def dispatch(self, minute, attempt, opening, quote):
            current, self.previous_quote = self.previous_quote, quote
            try:
                adapter.Leg.submit(self, minute, attempt, opening)
            finally:
                self.previous_quote = current

    class Run(adapter.Run):
        leg_type = PhysicalLeg
        delay = v3.AVAILABILITY

        def init(self, ctx):
            from rqalpha.const import INSTRUMENT_TYPE

            self.parent = self
            self.queue = []
            super().init(ctx)
            kind = INSTRUMENT_TYPE.FUTURE
            self.env.set_transaction_cost_decider(
                kind,
                v3.CostDecider(
                    self.env.get_transaction_cost_decider(kind),
                    {leg.contract: leg for leg in self.legs},
                    self.snapshot["slip"],
                ),
            )

        def handle_bar(self, ctx, bars):
            self.queue.clear()
            super().handle_bar(ctx, bars)
            check(len(self.queue) <= 1, "AMBIGUOUS_SUBMISSION")
            for opening, _, leg, minute, attempt, quote in self.queue:
                leg.dispatch(minute, attempt, opening, quote)

        def pre_settlement(self, event):
            for leg in self.legs:
                leg.expire_failed_exit()
            super().pre_settlement(event)

    return Run


def stitched(adapter, specs):
    terms = {c.contract: t for c, m, t in specs}
    if len(terms) == len(specs):
        return terms
    for k in ("SI2506", "SI2507"):
        parts = [(c, m, t) for c, m, t in specs if c.contract == k]
        days = [d for c, m, t in parts for d in adapter.execution_calendar(c, m)]
        check(days == sorted(set(days)) and len(parts) == 2, "OWNERSHIP_OVERLAP")
        sessions = sorted(
            {w for c, m, t in parts for w in m.sessions}, key=lambda w: w.start
        )
        combined = adapter.DatedCosts.load(
            adapter.bundle.parent / "historical-terms-2023-2026-v2/index.json",
            k,
            days,
            signal_frequency="60m",
            minimum_order_size=True,
            verified_sessions=tuple(sessions),
        )
        for c, m, t in parts:
            for day in adapter.execution_calendar(c, m):
                check(
                    t.rows[day] == combined.rows[day]
                    and t.margin_at_settlement[day]
                    == combined.margin_at_settlement[day]
                    and t.minimum_market_bounds[day]
                    == combined.minimum_market_bounds[day],
                    "REPEATED_TERMS_MISMATCH",
                )
        terms[k] = combined
    return terms


def run_one(v3, adapter, p, ticks, old, prepared, identity):
    s, pin, specs = prepared
    specs = [(replace(c, slippage_ticks=0), m, t) for c, m, t in specs]
    cfg = replace(specs[0][0], end=adapter.day(s["through"]))
    terms = stitched(adapter, specs)
    historical = json.loads(gzip.decompress(read(SOURCE / old["原始文件"])))
    first = historical["snapshot"]
    # This is a NEW execution dataset. The historical slices include a
    # rotated base digest. Retain the old signal and independently audited
    # dated cost identities, and verify actual H1 OHLC in adapter.prepare.
    slices = [
        [c.contract, m.slice_hash, t.rows_sha256, t.artifact_sha256]
        for c, m, t in specs
    ]
    for prior, current in zip(first["native"], slices, strict=True):
        check(prior[0] == current[0] and prior[2:] == current[2:], "DATED_TERMS_DRIFT")
    check(
        v3.digest(first) == historical["run_id"] == old["Run ID"]
        and first["input_sha256"] == pin
        and first["runner"] == (SI_SHA if p == "si" else ARCHIVE_SHA)
        and all(
            m.dataset_revision == BUNDLE_PIN and first["engine"] == m.compatibility
            for _, m, _ in specs
        ),
        "SOURCE_SLICE_DRIFT",
    )
    snap = dict(
        **identity,
        product=p,
        capital=str(cfg.initial_capital),
        slip=ticks,
        frequency="60m",
        since=s["since"],
        through=s["through"],
        input_sha256=v3.digest([pin, slices, MINUTE_PIN, BUNDLE_PIN]),
        signal_sha256=pin,
        minute_files=MINUTE_PIN,
        revision=BUNDLE_PIN,
        matches_old_execution_slices=slices == first["native"],
        physical_contracts=list(terms),
        native=slices,
        engine=first["engine"],
        archive=first["runner"],
        money_policy=adapter.MONEY_POLICY,
        decision_policy=first["decision_policy"],
        formula=first["formula"],
        availability_policy=first["availability_policy"],
        execution_policy="htdy_single_independent_cost_v3",
    )
    uid = v3.digest(snap)
    dest = OUT / f"{p}-{ticks}-{uid}.json.gz"
    check(dest.resolve() == dest, "OUTPUT_INVALID")
    if not dest.exists():
        runner = account(adapter, v3)(
            cfg,
            uid,
            specs,
            terms,
            s["segments"],
            s["rank1"],
            snap,
            lambda _: None,
            params=(),
            direction="both",
            inputs=s,
        )
        with localcontext(v3.MONEY_CONTEXT):
            result = v3.run_engine(runner)
        body = dict(snapshot=snap, run_id=uid, result=result, sha=v3.digest(result))
        with NamedTemporaryFile(dir=OUT, delete=False) as fh:
            fh.write(gzip.compress(v3.encode(body).encode(), compresslevel=3, mtime=0))
        Path(fh.name).replace(dest)
    raw = read(dest)
    body = json.loads(gzip.decompress(raw))
    check(
        v3.digest(body["snapshot"]) == body["run_id"] == uid
        and v3.digest(body["result"]) == body["sha"],
        "ARCHIVE_INVALID",
    )
    return dict(
        status="COMPLETED",
        run_id=uid,
        artifact=str(dest.relative_to(ROOT)),
        sha256=sha(raw),
        **summary(body["result"], ticks),
    )


def failure(exc, adapter):
    code = getattr(exc, "code", None) or (
        str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    )
    if not re.fullmatch("[A-Za-z0-9_]+", code):
        code = type(exc).__name__
    contract = getattr(adapter, "contract", None)
    print(
        "blocked",
        contract,
        code,
        [
            (Path(x.filename).name, x.lineno)
            for x in traceback.extract_tb(exc.__traceback__)[-6:]
        ],
    )
    return dict(status="BLOCKED", reason=f"{contract} {code}" if contract else code)


def load_adapters():
    # The native adapter imports the historical channel class by name.
    # Pin the same source as the initial run, even after other studies change it.
    sys.path.append(os.environ["HTDY_API_LIB"])
    channel = "phase1_donchian_native"
    raw_channel = subprocess.check_output(
        ["git", "show", CHANNEL_BASE + ":scripts/research/phase1_donchian_native.py"],
        cwd=ROOT,
    )
    sys.modules[channel] = load_module(
        CODE / (channel + ".py"), raw_channel, CHANNEL_SHA
    )
    raw = subprocess.check_output(
        ["git", "show", BASE + ":scripts/research/htdy_portfolio_native.py"], cwd=ROOT
    )
    v3 = load_module(CODE / "htdy_portfolio_native.py", raw, NATIVE_SHA)
    v3.archived_contract()
    adapters = {
        si: load_module(SOURCE / name, read(SOURCE / name), pin)
        for si, name, pin in [
            (False, "run.py", ARCHIVE_SHA),
            (True, "si_run.py", SI_SHA),
        ]
    }
    return v3, adapters


def batch():
    products, records, gaps = scope()
    v3, adapters = load_adapters()
    identity = dict(
        base=BASE,
        script=sha(read(Path(__file__).resolve())),
        inputs_code=sha(read(CODE / "htdy_universe_inputs.py")),
        v3=NATIVE_SHA,
        execution_code=sha(read(EXECUTION, EXECUTION_SHA)),
        rollover=v3.rollover_code_digest(),
        native_code=v3.code_digest("signed_futures"),
        adapters={
            n: CHANNEL_SHA if n == "phase1_donchian_native.py" else sha(read(CODE / n))
            for n in (
                "phase1_donchian_native.py",
                "newow_period_native.py",
                "htdy_portfolio.py",
            )
        },
    )
    entries = []
    with v3.bundle_access(v3.bundle), localcontext(v3.MONEY_CONTEXT):
        folder = v3.bundle / "h5/future"
        files = sorted(
            (item.name, sha(read(item)))
            for item in folder.iterdir()
            if item.suffix == ".h5"
        )
        check(
            len(files) == 578 and v3.digest(files) == MINUTE_PIN,
            "FROZEN_MINUTES_CHANGED",
        )
        for p in products:
            adapter = adapters[p == "si"]
            adapter.contract = None
            print("preflight", p)
            if p in gaps:
                failed = dict(status="BLOCKED", reason=gaps[p])
            else:
                try:
                    prepared = adapter.prepare(p)
                    failed = None
                except Exception as exc:
                    failed = failure(exc, adapter)
            for ticks in (1, 2):
                row = failed
                if not row:
                    try:
                        row = run_one(
                            v3, adapter, p, ticks, records[p, ticks], prepared, identity
                        )
                    except Exception as exc:
                        row = failure(exc, adapter)
                entries.append(dict(product=p.upper(), ticks=ticks, **row))
                print(p, ticks, row["status"], row.get("net_pnl", ""))
                gc.collect()
            if not failed:
                del prepared
        check(any(r["status"] == "COMPLETED" for r in entries), "NO_VERIFIED_RUN")
        publish(entries)


def publish(entries):
    check(len(entries) == 86, "INCOMPLETE_BATCH")
    with NamedTemporaryFile(
        "w", encoding="utf-8", newline="", dir=OUT, delete=False
    ) as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(entries)
    Path(fh.name).replace(OUT / "summary.csv")


def batch_lock():
    path = OUT / ".batch.lock"
    check(path.resolve() == path, "OUTPUT_INVALID")
    return path.open("a")


def main():
    sys.path[:0] = [
        str(CODE),
        str(ROOT / "services/quant-api"),
        str(ROOT / "packages/quant-core"),
        str(ROOT),
    ]
    if sys.argv[1:] == ["--native"]:
        OUT.mkdir(parents=True, exist_ok=True)
        check(OUT.resolve() == OUT, "OUTPUT_INVALID")
        with batch_lock() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            batch()
        return
    if sys.argv[1:] == ["--audit"]:
        from htdy_universe_audit import audit

        audit()
        return
    check(not sys.argv[1:], "INVALID_ARGUMENT")
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    from htdy_universe_inputs import build

    build()
    values, _ = profile(runtime_directory() / PROFILE)
    exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    lib = sysconfig.get_path("purelib")
    os.execve(
        exe,
        [exe, "-B", "-u", str(Path(__file__).resolve()), "--native"],
        {
            **os.environ,
            **{k: values[k] for k in PLUS},
            "GUIYI_BACKTEST_PLUS_BUNDLE": str(OUT / "inputs/bundle"),
            "API_LIB": lib,
            "HTDY_API_LIB": lib,
            "OPENBLAS_NUM_THREADS": "1",
        },
    )


if __name__ == "__main__":
    main()
